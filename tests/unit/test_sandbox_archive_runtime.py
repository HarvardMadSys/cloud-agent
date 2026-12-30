"""Revision and lifecycle tests for the sandbox manager's live archive controller."""

from __future__ import annotations

import subprocess
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.unit.test_shared_session_supervisor import _members

from cloud_agent_host.archive import sandbox_archive_runtime as archive_runtime
from cloud_agent_host.archive.running_retry import RunningRetry
from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
from cloud_agent_host.archive.sandbox_checkpoints import (
    SandboxCheckpointCapture,
    SandboxCheckpointStore,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
    from cloud_agent_shared.sandbox_restore import CheckpointRestore

_ACCOUNT = "123456789012"
_REGION = "us-east-1"
_KMS_KEY = "arn:aws:kms:us-east-1:123456789012:key/12345678-1234-1234-1234-123456789abc"
_KMS_KEY_2 = "arn:aws:kms:us-east-1:123456789012:key/abcdefab-1234-1234-1234-123456789abc"
_UNSAFE_CLOSE_ERROR = "https://user:secret@example.com/archive?token=leaked"


def _policy(
    revision: int,
    *,
    enabled: bool = True,
    region: str = _REGION,
    kms_key: str = _KMS_KEY,
    max_archive_bytes: int = 2 * 1024 * 1024 * 1024,
) -> dict[str, Any]:
    return SandboxArchivePolicy(
        enabled=enabled,
        region=region if enabled else "",
        kms_key_arn=kms_key if enabled else "",
        expected_bucket_owner=_ACCOUNT if enabled else "",
        max_archive_bytes=max_archive_bytes,
        revision=revision,
    ).as_dict()


class _Service:
    def __init__(self, config: SandboxArchivePolicy) -> None:
        self.config = config
        self.started = False
        self.closed = False
        self.close_calls = 0
        self.restore_entered = threading.Event()
        self.restore_release = threading.Event()
        self.fail_close = False
        self.fail_checkpoint: Exception | None = None
        self.checkpoints: list[tuple[str, int, int | None]] = []

    def start(self) -> None:
        self.started = True

    def close(self) -> None:
        self.closed = True
        self.close_calls += 1
        if self.fail_close:
            raise RuntimeError(_UNSAFE_CLOSE_ERROR)

    def status(self) -> dict[str, object]:
        return {"enabled": True, "running": self.started, "pending": 0}

    def restore_checkpoint(self, _sandbox_id: str, _restore: object) -> str:
        self.restore_entered.set()
        assert self.restore_release.wait(timeout=60)
        return "checkpoint-image"

    def capture_checkpoint(
        self, spec, _inspection, _members, *, start_seq=None, retry=None
    ) -> SimpleNamespace:
        self.checkpoints.append((spec.sandbox_id, spec.generation, start_seq))
        if self.fail_checkpoint is not None:
            raise self.fail_checkpoint
        return SimpleNamespace(size_bytes=10, new_layer_bytes=5, durations_ms={})


def _controller(root: Path | None = None) -> tuple[SandboxArchiveController, list[_Service]]:
    """A controller, and each service it makes. With ``root`` it keeps checkpoint records there."""
    services: list[_Service] = []

    def factory(config: SandboxArchivePolicy) -> _Service:
        service = _Service(config)
        services.append(service)
        return service

    return (
        SandboxArchiveController(
            object(),  # type: ignore[arg-type]
            namespace="pool-east",
            service_factory=factory,
            checkpoint_capture=None
            if root is None
            else SandboxCheckpointCapture(
                docker_binary="docker",
                spool_dir=root / "spool",
                store=SandboxCheckpointStore(root / "checkpoints"),
                run=lambda argv, **_kwargs: subprocess.CompletedProcess(argv, 0, "", ""),
            ),
        ),
        services,
    )


def test_unknown_policy_is_distinct_from_explicit_disabled_policy() -> None:
    controller, services = _controller()
    controller.start()

    assert controller.status() == {
        "configured": False,
        "enabled": False,
        "running": False,
        "applied_revision": None,
    }
    answer = controller.apply(_policy(4, enabled=False))

    assert answer["configured"] is True
    assert answer["enabled"] is False
    assert answer["running"] is False
    assert answer["applied_revision"] == 4
    assert services == []
    controller.close()


def test_revisions_are_monotonic_and_equal_revision_is_idempotent_only() -> None:
    controller, services = _controller()
    controller.start()

    assert controller.apply(_policy(7))["applied_revision"] == 7
    assert services[0].started is True
    assert controller.apply(_policy(7))["applied_revision"] == 7
    assert len(services) == 1, "an idempotent heartbeat does not allocate another service"
    with pytest.raises(ValueError, match="without a new revision"):
        controller.apply(_policy(7, enabled=False))
    with pytest.raises(ValueError, match="stale"):
        controller.apply(_policy(6))
    assert controller.apply(_policy(7))["applied_revision"] == 7
    controller.close()


def test_in_flight_call_keeps_its_service_until_the_revision_swaps() -> None:
    controller, services = _controller()
    controller.start()
    controller.apply(_policy(1))
    first = services[0]
    result: list[str] = []
    call = threading.Thread(
        target=lambda: result.append(
            controller.restore_checkpoint("asbx", cast("CheckpointRestore", object()))
        )
    )
    call.start()
    assert first.restore_entered.wait(timeout=30)

    controller.apply(_policy(2))

    assert first.closed is False
    assert services[1].started is True
    first.restore_release.set()
    call.join(timeout=30)
    assert not call.is_alive()
    assert result == ["checkpoint-image"]
    assert first.closed is True
    assert first.close_calls == 1
    controller.close()


def test_retired_client_close_failure_cannot_rollback_policy_application(
    caplog: pytest.LogCaptureFixture,
) -> None:
    controller, services = _controller()
    controller.start()
    controller.apply(_policy(1))
    services[0].fail_close = True

    status = controller.apply(_policy(2))

    assert status["applied_revision"] == 2
    assert services[0].close_calls == 1
    assert services[1].started is True
    record = next(
        record
        for record in caplog.records
        if getattr(record, "event", None) == "sandbox_archive_service_close_failed"
    )
    assert record.error_type == "RuntimeError"  # type: ignore[attr-defined]
    assert record.exc_info is None
    assert _UNSAFE_CLOSE_ERROR not in caplog.text
    controller.close()


def test_default_factory_shares_one_capture_gate_across_policy_revisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gates: list[CaptureGate] = []
    services: list[_Service] = []

    class Uploader:
        def __init__(self, config, **_kwargs: Any) -> None:
            self.config = config

    class Service(_Service):
        def __init__(self, _manager, *, uploader, capture_slots, **_kwargs: Any) -> None:
            super().__init__(uploader.config)
            gates.append(capture_slots)
            services.append(self)

    monkeypatch.setattr(archive_runtime, "SandboxArchiveS3Uploader", Uploader)
    monkeypatch.setattr(archive_runtime, "SandboxArchiveService", Service)
    controller = SandboxArchiveController(  # type: ignore[arg-type]
        object(),
        namespace="pool-east",
    )
    controller.start()

    controller.apply(_policy(1))
    controller.apply(_policy(2))

    assert len(gates) == 2
    assert gates[0] is gates[1]
    slot = gates[0].acquire(timeout=0)
    assert slot is not None
    assert not gates[1].acquire(timeout=0)
    gates[0].release(slot)
    assert services[0].close_calls == 1
    controller.close()
    assert services[1].close_calls == 1


_SPEC = SimpleNamespace(sandbox_id="asbx", generation=3)
_STOPPED = SimpleNamespace(
    container_id="container", running=False, started_at="2026-01-01T00:00:00Z"
)
_MEMBERS = tuple(_members())


def _owed(controller: SandboxArchiveController) -> int | None:
    """The run that a stopped container's record says a checkpoint is owed of."""
    return controller.checkpoint_start_seq(_SPEC, _STOPPED)  # type: ignore[arg-type]


def _started(root: Path, **policy: Any) -> tuple[SandboxArchiveController, list[_Service]]:
    controller, services = _controller(root)
    controller.start()
    controller.apply({**_policy(1), **policy})
    controller.owe_checkpoint(_SPEC, _STOPPED, _MEMBERS, start_seq=7)  # type: ignore[arg-type]
    return controller, services


def _take(controller: SandboxArchiveController) -> None:
    controller.take_checkpoint(_SPEC, _STOPPED, _MEMBERS, start_seq=7)  # type: ignore[arg-type]


def test_a_clean_stop_takes_the_checkpoint_it_owes(tmp_path: Path) -> None:
    # No switch in the policy: enabled archives checkpoint by default.
    controller, services = _started(tmp_path)
    assert _owed(controller) == 7

    _take(controller)

    assert services[0].checkpoints == [("asbx", 3, 7)]
    assert _owed(controller) is None
    controller.close()


def test_a_failed_checkpoint_never_fails_the_clean_stop(
    caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    controller, services = _started(tmp_path)
    services[0].fail_checkpoint = RuntimeError("commit failed")

    _take(controller)

    assert services[0].checkpoints == [("asbx", 3, 7)]
    assert any(
        getattr(record, "event", None) == "sandbox_checkpoint_failed" for record in caplog.records
    )
    controller.close()


def test_no_checkpoint_when_an_admin_opts_out(tmp_path: Path) -> None:
    controller, services = _started(tmp_path, checkpoints_enabled=False)
    assert _owed(controller) is None

    _take(controller)

    assert services[0].checkpoints == []
    controller.close()


@pytest.mark.parametrize(
    "turned_off",
    [
        {"enabled": True, "checkpoints_enabled": False},
        {"enabled": False, "checkpoints_enabled": False},
        # Archives turned off as a whole leave the switch for checkpoints where it was.
        {"enabled": False, "checkpoints_enabled": True},
    ],
)
@pytest.mark.parametrize("retried", [False, True])
def test_checkpoints_turned_off_since_the_stop_began_are_owed_no_more(
    turned_off: dict[str, bool], retried: bool, tmp_path: Path
) -> None:
    controller, services = _started(tmp_path)
    if retried:
        controller.leave_checkpoint(_SPEC, _STOPPED)  # type: ignore[arg-type]
        assert controller.checkpoints_due() == ["asbx"]
    policy = _policy(2, enabled=turned_off["enabled"])
    controller.apply({**policy, "checkpoints_enabled": turned_off["checkpoints_enabled"]})

    if retried:
        controller.retry_checkpoint(_SPEC, _STOPPED, RunningRetry())  # type: ignore[arg-type]
    else:
        _take(controller)

    assert all(service.checkpoints == [] for service in services)
    assert _owed(controller) is None
    assert controller.checkpoints_due() == []
    controller.close()


def test_a_run_whose_history_was_not_flushed_owes_nothing_and_the_next_one_does(
    tmp_path: Path,
) -> None:
    controller, services = _started(tmp_path)

    controller.drop_checkpoint(_SPEC, _STOPPED)  # type: ignore[arg-type]

    assert _owed(controller) is None
    # A record of the run that was being written while it stopped does not bring it back.
    controller.record_run(_SPEC, _STOPPED, _MEMBERS, start_seq=7)  # type: ignore[arg-type]
    assert _owed(controller) is None
    assert controller.checkpoints_due() == []

    controller.started("asbx")
    later: Any = SimpleNamespace(**{**vars(_STOPPED), "started_at": "2026-01-02T00:00:00Z"})
    controller.owe_checkpoint(_SPEC, later, _MEMBERS, start_seq=8)  # type: ignore[arg-type]
    controller.take_checkpoint(_SPEC, later, _MEMBERS, start_seq=8)  # type: ignore[arg-type]
    assert services[0].checkpoints == [("asbx", 3, 8)]
    controller.close()


def test_a_stop_before_a_policy_arrives_leaves_its_checkpoint_to_a_retry(tmp_path: Path) -> None:
    controller, _services = _controller(tmp_path)
    controller.start()
    controller.owe_checkpoint(_SPEC, _STOPPED, _MEMBERS, start_seq=7)  # type: ignore[arg-type]

    _take(controller)

    assert _owed(controller) == 7
    assert controller.checkpoints_due() == []
    controller.apply(_policy(1))
    assert controller.checkpoints_due() == ["asbx"]
    controller.close()

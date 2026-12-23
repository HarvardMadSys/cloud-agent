"""A workspace too large to archive never keeps its chat from going on."""

from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.unit.test_sandbox_archives import (
    _CONTAINER_ID,
    _Manager,
    _spec as _baseline_spec,
    _Uploader,
)
from tests.unit.test_shared_session_supervisor import _members
from tests.unit.test_superseded_archive_lifecycle import (
    _BRIDGE,
    _NAMESPACE,
    _Bucket,
    _Docker,
    _spec,
)

from cloud_agent_host import sandbox_manager
from cloud_agent_host.archive import sandbox_archives
from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
from cloud_agent_host.archive.sandbox_archives import (
    SCRATCH_DISK_RESERVE_BYTES,
    SandboxArchiveService,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.sandbox_incidents import SandboxIncidents
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy
from cloud_agent_shared.sandbox_incidents import SandboxIncident

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cloud_agent_host.archive.sandbox_archive_s3 import SandboxArchiveS3Uploader
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager

_LIMIT = 64 * 1024
#: Zeros compress to almost nothing, random bytes not at all.
_COMPRESSIBLE = bytes(3 * _LIMIT)
_TOO_LARGE = {
    "uncompressed": bytes(4 * _LIMIT + 1),
    "compressed": os.urandom(2 * _LIMIT),
}


def _policy(revision: int = 1, *, limit: int = _LIMIT) -> dict[str, Any]:
    return SandboxArchivePolicy(
        enabled=True,
        region="us-east-1",
        kms_key_arn="arn:aws:kms:us-east-1:123456789012:key/12345678-1234-1234-1234-123456789abc",
        expected_bucket_owner="123456789012",
        max_archive_bytes=limit,
        multipart_threshold_bytes=1024,
        checkpoints_enabled=False,
        revision=revision,
    ).as_dict()


def _controller(
    manager: Any,
    uploader: Callable[[SandboxArchivePolicy], Any],
    *,
    clock: Callable[[], float] = time.monotonic,
    incidents: SandboxIncidents | None = None,
) -> SandboxArchiveController:
    def service(config: SandboxArchivePolicy) -> SandboxArchiveService:
        return SandboxArchiveService(
            cast("ChatSandboxManager", manager),
            namespace=_NAMESPACE,
            uploader=cast("SandboxArchiveS3Uploader", uploader(config)),
            capture_slots=CaptureGate(1),
            retry_delay_s=0,
            clock=clock,
        )

    controller = SandboxArchiveController(
        manager,
        namespace=_NAMESPACE,
        service_factory=service,
        on_too_large=None if incidents is None else incidents.observe_archive_too_large,
    )
    controller.start()
    return controller


def _host(
    docker: _Docker, bucket: _Bucket, **options: Any
) -> tuple[SharedChatSessionSupervisor, SandboxArchiveController]:
    controller = _controller(docker, bucket.uploader, **options)
    supervisor = SharedChatSessionSupervisor(
        cast("ChatSandboxManager", docker), archive_policy=ControllerArchivePolicy(controller)
    )
    return supervisor, controller


def _running(workspace: bytes) -> _Docker:
    docker = _Docker()
    docker.workspace = workspace
    docker.items[_spec().container_name] = docker._inspection(_spec(), running=True)
    return docker


def _state(docker: _Docker) -> str:
    assert docker.marker is not None
    return json.loads(docker.marker)["state"]


def _incidents() -> SandboxIncidents:
    return SandboxIncidents(read_journals=lambda *_args: None, clock=lambda: 1_000.0)


def _assert_reported(incidents: SandboxIncidents, sandbox_id: str) -> None:
    """The next heartbeat carries one row the control plane accepts."""
    [row] = incidents.outbox.pending(sandbox_id)
    assert SandboxIncident.model_validate(row).is_valid()
    assert (row["kind"], row["scope"]) == ("archive_too_large", "sandbox")
    assert row["details"] == {"limit": _LIMIT}


def _start_again(supervisor: SharedChatSessionSupervisor) -> None:
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:2",
        activation_generation=2,
        has_settled_context=True,
        manifest=_members(),
    )
    assert lease.token


def test_a_workspace_over_the_limit_only_before_compression_is_archived() -> None:
    docker, bucket = _running(_COMPRESSIBLE), _Bucket()
    supervisor, controller = _host(docker, bucket)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())

    supervisor.stop_if_idle("athr_source", generation=1)

    [key] = bucket.keys("final")
    assert len(bucket.objects[key]) < _LIMIT
    assert _state(docker) == "uploaded"
    _start_again(supervisor)


@pytest.mark.parametrize("size", _TOO_LARGE)
def test_a_workspace_too_large_to_archive_is_skipped_and_its_chat_goes_on(
    size: str, caplog: pytest.LogCaptureFixture
) -> None:
    docker, bucket, incidents = _running(_TOO_LARGE[size]), _Bucket(), _incidents()
    supervisor, controller = _host(docker, bucket, incidents=incidents)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())

    supervisor.stop_if_idle("athr_source", generation=1)

    assert _state(docker) == "skipped"
    assert bucket.objects == {}
    assert docker.items[_spec().container_name].networks == ()
    [skipped] = [
        record.__dict__
        for record in caplog.records
        if record.__dict__.get("event") == "sandbox_final_archive_skipped"
    ]
    assert "too large to archive" in skipped["message"]
    assert skipped["sandbox_id"] == _spec().sandbox_id
    assert (skipped["reason"], skipped["max_archive_bytes"]) == ("too_large", _LIMIT)
    _assert_reported(incidents, _spec().sandbox_id)

    # Nothing is owed: the workspace is not exported again.
    exported = list(docker.exports)
    supervisor.reconcile()
    assert docker.exports == exported

    # A deletion is admitted, the owner can open the workspace, and a turn can start it.
    supervisor.begin_archive(
        "athr_source", request_id="req-1", generation=1, container_id="container-shared"
    )
    supervisor.abort_archive(_spec(), request_id="req-1", container_id="container-shared")
    token, _descriptor = supervisor.operation_opened("athr_source", start_seq=7)
    supervisor.operation_closed("athr_source", token)
    _start_again(supervisor)


@pytest.mark.parametrize(
    ("workspace", "state"),
    [
        pytest.param(_COMPRESSIBLE, "uploaded", id="fits-once-compressed"),
        pytest.param(_TOO_LARGE["uncompressed"], "skipped", id="too-large"),
    ],
)
def test_a_final_an_earlier_process_left_pending_ends_at_the_next_start(
    workspace: bytes, state: str
) -> None:
    """The marker pins the policy it was written under, whatever the limit is now."""
    docker, bucket = _running(workspace), _Bucket()
    earlier = _controller(docker, bucket.uploader)
    earlier.apply(_policy())
    earlier.prepare_final(_spec(), docker.items[_spec().container_name])
    docker.stop(_spec(), release_networks=False)
    earlier.close()
    assert _state(docker) == "pending"
    assert docker.items[_spec().container_name].networks == (_BRIDGE,)

    supervisor, controller = _host(docker, bucket)
    controller.apply(_policy(2, limit=16 * _LIMIT))
    supervisor.reconcile()

    assert _state(docker) == state
    supervisor.register_manifest(_spec(), _members())
    _start_again(supervisor)


@pytest.mark.parametrize(
    "free",
    [
        pytest.param(0, id="no-room"),
        pytest.param(SCRATCH_DISK_RESERVE_BYTES + 1024, id="too-little-room"),
    ],
)
def test_a_final_the_disk_has_no_room_for_is_stored_once_there_is_space(
    monkeypatch: pytest.MonkeyPatch, free: int
) -> None:
    """The workspace is an ordinary one: only the disk was full."""
    disk = SimpleNamespace(free=free)
    monkeypatch.setattr(sandbox_archives.shutil, "disk_usage", lambda _path: disk)
    docker, bucket, incidents = _running(os.urandom(_LIMIT // 2)), _Bucket(), _incidents()
    supervisor, controller = _host(docker, bucket, incidents=incidents)
    controller.apply(_policy())
    supervisor.register_manifest(_spec(), _members())

    with pytest.raises(SandboxError, match="too little free space"):
        supervisor.stop_if_idle("athr_source", generation=1)
    supervisor.reconcile()
    assert _state(docker) == "pending"
    assert incidents.outbox.pending(_spec().sandbox_id) == []

    disk.free = 100 * SCRATCH_DISK_RESERVE_BYTES
    supervisor.reconcile()

    assert _state(docker) == "uploaded"
    assert len(bucket.keys("final")) == 1
    _start_again(supervisor)


class _SlowDocker(_Docker):
    """Docker whose first ``slow`` exports of a workspace use up all the time they may take."""

    def __init__(self, workspace: bytes, *, slow: int) -> None:
        super().__init__()
        self.workspace = workspace
        self.items[_spec().container_name] = self._inspection(_spec(), running=True)
        self.slow = slow
        self.now = 0.0

    def export_archive(self, spec, path, destination, *, deadline: float, **kwargs: Any) -> int:
        written = super().export_archive(spec, path, destination, deadline=deadline, **kwargs)
        if path == "/workspace" and self.slow:
            self.slow -= 1
            self.now = deadline
        return written


def _stop_slowly(docker: _SlowDocker, bucket: _Bucket) -> list[str]:
    """Stop the group, then reconcile it in a new process each time; the marker's states."""
    states = []
    for attempt in range(4):
        supervisor, controller = _host(docker, bucket, clock=lambda: docker.now)
        controller.apply(_policy())
        if attempt == 0:
            supervisor.register_manifest(_spec(), _members())
            with pytest.raises(SandboxError, match=r"timed out|not built"):
                supervisor.stop_if_idle("athr_source", generation=1)
        else:
            supervisor.reconcile()
        states.append(_state(docker))
    return states


@pytest.mark.parametrize(
    ("workspace", "slow", "states"),
    [
        pytest.param(
            _COMPRESSIBLE, 9, ["pending", "pending", "skipped", "skipped"], id="large-every-time"
        ),
        pytest.param(
            _COMPRESSIBLE, 2, ["pending", "pending", "uploaded", "uploaded"], id="large-twice"
        ),
        pytest.param(bytes(_LIMIT), 9, ["pending"] * 4, id="within-the-limit-every-time"),
    ],
)
def test_a_final_that_runs_out_of_time_is_skipped_only_if_large_and_after_three_builds(
    workspace: bytes, slow: int, states: list[str]
) -> None:
    """The count is in the marker: each build here is another process's."""
    docker, bucket = _SlowDocker(workspace, slow=slow), _Bucket()

    assert _stop_slowly(docker, bucket) == states
    assert len(bucket.keys("final")) == states.count("uploaded") // 2


def test_a_first_prompt_does_not_wait_for_a_large_workspace_to_be_built_again() -> None:
    now = 0.0

    class Slow(_Checkout):
        def export_archive(self, *args: Any, deadline: float | None = None, **kwargs: Any) -> int:
            nonlocal now
            written = super().export_archive(*args, deadline=deadline, **kwargs)
            assert deadline is not None
            now = deadline
            return written

    checkout = Slow(_COMPRESSIBLE)
    controller = _controller(checkout, _Uploader, clock=lambda: now)
    controller.apply(_policy())

    assert checkout.capture(controller) == {"enabled": True, "stored": False, "upload": "skipped"}


class _Checkout(_Manager):
    """A prepared new chat whose workspace tar is ``workspace``."""

    def __init__(self, workspace: bytes) -> None:
        super().__init__(_baseline_spec(), running=True)
        self.payloads["/workspace"] = workspace

    def capture(self, controller: SandboxArchiveController) -> dict[str, object]:
        return controller.capture_initial(
            RetainedChatBackend(cast("ChatSandboxManager", self), _baseline_spec()),
            expected_container_id=_CONTAINER_ID,
            preparation_id="ajob_initial",
            base_sha="b" * 40,
        )


@pytest.mark.parametrize("size", _TOO_LARGE)
def test_a_new_chat_too_large_to_archive_takes_its_first_prompt_without_one(
    size: str, caplog: pytest.LogCaptureFixture
) -> None:
    checkout, uploaders, incidents = _Checkout(_TOO_LARGE[size]), [], _incidents()

    def uploader(config: SandboxArchivePolicy) -> _Uploader:
        uploaders.append(_Uploader(config))
        return uploaders[-1]

    controller = _controller(checkout, uploader, incidents=incidents)
    controller.apply(_policy())

    assert checkout.capture(controller) == {"enabled": True, "stored": False, "upload": "skipped"}

    assert checkout.marker is None
    assert [each.calls for each in uploaders] == [[]]
    [skipped] = [
        record.__dict__
        for record in caplog.records
        if record.__dict__.get("event") == "sandbox_initial_archive_skipped"
    ]
    assert (skipped["reason"], skipped["max_archive_bytes"]) == ("too_large", _LIMIT)
    _assert_reported(incidents, _baseline_spec().sandbox_id)


def test_a_marked_workspace_that_outgrew_the_limit_is_not_taken_for_a_skipped_one() -> None:
    """Its marker says an archive was prepared, so only that archive's bytes may answer."""
    checkout = _Checkout(_COMPRESSIBLE)
    controller = _controller(
        checkout, lambda config: _Uploader(config, outcomes=[RuntimeError("lost")] * 3)
    )
    controller.apply(_policy())
    with pytest.raises(Exception, match="could not be stored"):
        checkout.capture(controller)
    assert checkout.marker is not None

    checkout.payloads["/workspace"] = _TOO_LARGE["uncompressed"]
    with pytest.raises(ArchiveExportTooLarge):
        checkout.capture(controller)


def test_the_sandbox_manager_reports_what_its_archives_skip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENT_SANDBOX_ARCHIVE_STATE_DIR", str(tmp_path))
    docker, incidents = _running(_TOO_LARGE["uncompressed"]), _incidents()
    monkeypatch.setattr(
        docker,
        "backend",
        SimpleNamespace(docker_binary="docker", sandbox_namespace=_NAMESPACE),
        raising=False,
    )
    controller, _store = sandbox_manager._archive_parts(
        cast("ChatSandboxManager", docker), token="host-secret", incidents=incidents
    )
    controller.start()
    try:
        controller.apply(_policy())
        controller.prepare_final(_spec(), docker.items[_spec().container_name])
        stopped = docker.stop(_spec(), release_networks=False)
        controller.queue_final(_spec(), stopped, ())
    finally:
        controller.close()

    _assert_reported(incidents, _spec().sandbox_id)

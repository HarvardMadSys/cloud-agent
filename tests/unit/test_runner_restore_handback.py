"""A restore that fails on this host hands the turn back instead of failing it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest
from tests.unit.test_environment_snapshots import _ref
from tests.unit.test_runner_host_settings import _JOB, _stamp
from tests.unit.test_runner_source_prefetch import Source, _run_turn

from cloud_agent_host import control_plane_client
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.runtimes import get_runtime
from cloud_agent_host.sandbox_manager_client import SandboxManagerError, sandbox_manager_from_env
from cloud_agent_host.session_lifecycle import ARCHIVE_OPERATION_TIMEOUT_S
from cloud_agent_host.turn import group_reservation, shared_live_attempt, source_preparation
from cloud_agent_host.turn.startup_requests import LAST_UNANSWERED_ATTEMPT
from cloud_agent_shared.contract.manager_start import RESTORE_FAILED, CheckpointRead
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Callable

_RESTORE = {
    "checkpoint_id": "c" * 32,
    "object_key": "cloud-agent/sandbox/v2/" + "d" * 64 + "/g1/" + "c" * 32 + ".oci.tar",
    "version_id": "version-1",
    "sha256": "e" * 64,
    "size_bytes": 4096,
    "base_image": "ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:" + "a" * 64,
    "format_version": 1,
}


def _restoring_turn(
    monkeypatch,
    *,
    acquire_error: Exception | Callable[..., Any],
    group_after_abandon: dict[str, Any],
) -> SimpleNamespace:
    source = Source()
    monkeypatch.setattr(source_preparation, "prepare_worktree", source.prepare_worktree)
    monkeypatch.setattr(source_preparation, "build_source_archive", source.build_source_archive)
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", _stamp)
    manager = Mock()
    manager.backend = backend
    monkeypatch.setattr(group_reservation, "ChatSandboxManager", lambda _backend: manager)
    control = Mock(spec=control_plane_client.ControlPlane, redactor=SecretRedactor({}))
    control.reserve_chat_sandbox.side_effect = lambda seed: {
        **seed,
        "thread_id": _JOB.thread_id,
        "generation": 2,
        "activation_generation": 3,
        "resident_slot_id": 0,
        "state": "restoring",
        "start_seq": 9,
        "restore": _RESTORE,
        "last_settled_job_id": "ajob_0",
        "native_session_id": "native-1",
    }
    control.abandon_chat_sandbox.return_value = group_after_abandon
    supervisor = Mock()
    supervisor.acquire_shared.side_effect = acquire_error
    monkeypatch.setattr(shared_live_attempt, "sandbox_manager_from_env", lambda: supervisor)
    monkeypatch.setenv("AGENT_SHARED_RESIDENT_CAPACITY", "8")
    monkeypatch.setenv("AGENT_CHAT_IDLE_TIMEOUT_S", "1800")
    finish = Mock()
    result = shared_live_attempt._run_shared_live_attempt(
        runtime=get_runtime("claude-code"),
        job=_JOB,
        control=control,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
        backend=backend,
        host="host-a",
        finish_attempt=finish,
        host_settings={},
    )
    return SimpleNamespace(result=result, finish=finish, control=control, supervisor=supervisor)


def test_a_failed_restore_returns_the_group_to_its_checkpoint_and_the_turn_to_the_queue(
    monkeypatch,
):
    turn = _restoring_turn(
        monkeypatch,
        acquire_error=SandboxManagerError(424, "checkpoint blob does not match its digest"),
        group_after_abandon={"state": "cold"},
    )

    kwargs = turn.supervisor.acquire_shared.call_args.kwargs
    assert kwargs["restore"] == _RESTORE
    assert kwargs["start_seq"] == 9
    assert kwargs["expected_container_id"] is None
    abandon = turn.control.abandon_chat_sandbox.call_args.kwargs
    assert abandon["lost"] is False
    assert abandon["checkpoint_valid"] is None
    assert abandon["sandbox_generation"] == 2
    turn.control.release_turn.assert_called_once_with("sandbox_restore_failed")
    turn.finish.assert_not_called()
    assert turn.result == 0


def _restore_failed(detail: str, *, valid: bool) -> SandboxManagerError:
    """The refusal of a restore that got as far as reading the checkpoint."""
    read = CheckpointRead(checkpoint_valid=valid)
    return SandboxManagerError(424, detail, refusal=RESTORE_FAILED, facts=read)


def test_an_invalid_checkpoint_is_reported_as_one(monkeypatch):
    """The control plane may give up on it, unlike on a restore this host could not do."""
    turn = _restoring_turn(
        monkeypatch,
        acquire_error=_restore_failed("checkpoint blob does not match its digest", valid=False),
        group_after_abandon={"state": "cold"},
    )

    abandon = turn.control.abandon_chat_sandbox.call_args.kwargs
    assert (abandon["lost"], abandon["checkpoint_valid"]) == (False, False)
    turn.control.release_turn.assert_called_once_with("sandbox_checkpoint_invalid")


def test_a_restore_that_read_the_checkpoint_says_so(monkeypatch):
    turn = _restoring_turn(
        monkeypatch,
        acquire_error=_restore_failed("no space left on device", valid=True),
        group_after_abandon={"state": "cold"},
    )

    assert turn.control.abandon_chat_sandbox.call_args.kwargs["checkpoint_valid"] is True
    turn.control.release_turn.assert_called_once_with("sandbox_restore_failed")


def test_a_restore_that_worked_says_so_when_a_later_step_fails(monkeypatch):
    """An earlier host's report against the checkpoint must not outlive it."""
    turn = _restoring_turn(
        monkeypatch,
        # The host made the container, and answers for another activation.
        acquire_error=lambda *_args, **_kwargs: {
            "token": "lease-token",
            "activation_generation": 99,
            "container_id": "container-new",
        },
        group_after_abandon={"state": "cold"},
    )

    assert turn.control.abandon_chat_sandbox.call_args.kwargs["checkpoint_valid"] is True


def test_a_checkpoint_given_up_on_fails_the_turn(monkeypatch):
    turn = _restoring_turn(
        monkeypatch,
        acquire_error=_restore_failed("checkpoint blob does not match its digest", valid=False),
        group_after_abandon={"state": "lost"},
    )

    turn.control.release_turn.assert_not_called()
    assert turn.finish.call_args.args[0] == "failed"
    assert turn.finish.call_args.args[1] == "sandbox restore failed"
    assert turn.result == 2


@pytest.mark.parametrize("status", [410, 503])
def test_other_failures_of_a_restoring_turn_are_not_hand_backs(monkeypatch, status):
    turn = _restoring_turn(
        monkeypatch,
        acquire_error=SandboxManagerError(status, "something else"),
        group_after_abandon={"state": "cold"},
    )

    turn.control.release_turn.assert_not_called()
    assert turn.result == 2
    # Also for a container this restore made and then lost: the checkpoint has the chat.
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False


# ── an acquire that takes the host minutes ─────────────────────────────────


def _acquire_answered_after(monkeypatch, seconds: float) -> Callable[..., Any]:
    """The runner's own client, whose sandbox manager reports a failed load after ``seconds``."""
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", "http://manager")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "t" * 40)
    client = sandbox_manager_from_env()

    def answer(request: httpx.Request) -> httpx.Response:
        if request.extensions["timeout"]["read"] < seconds:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(424, json={"detail": "the checkpoint could not be loaded"})

    monkeypatch.setattr(
        client,
        "_client",
        httpx.Client(transport=httpx.MockTransport(answer), timeout=client._client.timeout),
    )
    return client.acquire_shared


@pytest.mark.parametrize(
    ("answered_after", "logged"),
    [
        (ARCHIVE_OPERATION_TIMEOUT_S, "the checkpoint could not be loaded"),
        (float("inf"), "shared Session Supervisor did not answer in time"),
    ],
)
def test_a_slow_restore_never_fails_the_message(monkeypatch, caplog, answered_after, logged):
    """The runner hears how a restore ended up to the host's deadline, and then gives up."""
    turn = _restoring_turn(
        monkeypatch,
        acquire_error=_acquire_answered_after(monkeypatch, answered_after),
        group_after_abandon={"state": "cold"},
    )

    abandon = turn.control.abandon_chat_sandbox.call_args.kwargs
    assert (abandon["lost"], abandon["detail"]) == (False, "sandbox restore failed")
    assert f"SandboxManagerError: {logged!r}" in caplog.text
    turn.control.release_turn.assert_called_once_with("sandbox_restore_failed")
    turn.finish.assert_not_called()
    assert turn.result == 0


def _turn_loading_a_snapshot(monkeypatch, acquire: Callable[..., Any], **job_changes: Any) -> Any:
    monkeypatch.setattr(
        shared_live_attempt,
        "_choose_environment_snapshot",
        lambda *_args, **_kwargs: (_ref(), None),
    )

    def configure(_manager: Any, supervisor: Any) -> None:
        supervisor.acquire_shared.side_effect = acquire

    return _run_turn(monkeypatch, Source(), configure=configure, job_changes=job_changes)


def test_a_snapshot_load_that_is_never_answered_returns_the_turn_to_the_queue(monkeypatch):
    acquire = _acquire_answered_after(monkeypatch, float("inf"))

    turn = _turn_loading_a_snapshot(monkeypatch, acquire)

    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    turn.control.release_turn.assert_called_once_with("sandbox_manager_timeout")
    turn.finish.assert_not_called()


def test_a_snapshot_load_unanswered_in_every_attempt_fails_the_turn_in_the_end(monkeypatch):
    """A hand-back spends no attempt, so the turn would otherwise go round for ever."""
    acquire = _acquire_answered_after(monkeypatch, float("inf"))

    turn = _turn_loading_a_snapshot(monkeypatch, acquire, attempt_no=LAST_UNANSWERED_ATTEMPT)

    turn.control.release_turn.assert_not_called()
    assert turn.finish.call_args.args[:2] == (
        "failed",
        "sandbox could not be prepared for this message",
    )


def test_a_snapshot_load_that_fails_for_another_reason_is_not_a_hand_back(monkeypatch):
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise SandboxManagerError(503, "shared Session Supervisor is unavailable")

    turn = _turn_loading_a_snapshot(monkeypatch, refuse)

    turn.control.release_turn.assert_not_called()
    assert turn.finish.call_args.args[0] == "failed"

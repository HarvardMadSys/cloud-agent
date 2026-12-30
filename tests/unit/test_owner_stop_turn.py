"""The owner's Stop on the host: it reaches the turn at once, and the chat goes on."""

from __future__ import annotations

import logging
import threading
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.process_backend import ProcessBackend
from tests.support.runner_fakes import settlements
from tests.unit.test_agent_runner import (
    _JOB,
    _Control,
    _probe_then_replace,
    _run_shared_boundary_case,
)

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.supervisor.member_sessions import MemberSessions
from cloud_agent_host.turn import turn_stream

_STOPPED = ("lifecycle", {"phase": "cancelled_by_owner"})


# ── the sandbox manager's stop-turn request ────────────────────────────────


def _member_sessions(member) -> MemberSessions:
    sessions = MemberSessions.__new__(MemberSessions)
    group = SimpleNamespace(life=SimpleNamespace(stop=None), members={"athr_1": member})
    sessions._state = SimpleNamespace(lock=threading.RLock(), members={"athr_1": group})
    return sessions


def _running_member(*, owner="attempt:7", alive=True):
    turn = SimpleNamespace(interrupts=0)
    turn.interrupt = lambda: setattr(turn, "interrupts", turn.interrupts + 1)
    member = SimpleNamespace(
        lease_token="lease",
        lease_owner=owner,
        transport=SimpleNamespace(alive=alive),
        current_turn=turn,
    )
    return member, turn


def test_a_stop_interrupts_only_the_turn_of_the_attempt_it_names():
    member, turn = _running_member()
    sessions = _member_sessions(member)

    # A later attempt that re-leased the member is not stopped by an older Stop.
    assert sessions.stop_turn("athr_1", owner="attempt:6") is False
    assert sessions.stop_turn("athr_9", owner="attempt:7") is False
    assert turn.interrupts == 0

    assert sessions.stop_turn("athr_1", owner="attempt:7") is True
    assert turn.interrupts == 1


@pytest.mark.parametrize(
    ("owner", "alive"),
    [("runner-1", True), ("attempt:7", False)],
)
def test_a_stop_needs_an_attempt_owner_and_a_live_process(owner, alive):
    member, turn = _running_member(owner=owner, alive=alive)

    assert _member_sessions(member).stop_turn("athr_1", owner=owner) is False
    assert turn.interrupts == 0


class _StopSupervisor:
    """The sandbox manager's view of the supervisor for a Stop: one method, recorded."""

    def __init__(self, interrupted: bool) -> None:
        self.interrupted = interrupted
        self.calls: list[tuple[str, str]] = []

    def refuse_deleted(self, _deleted) -> None:
        """No sandbox is deleted here."""

    def stop_turn(self, thread_id: str, *, owner: str) -> bool:
        self.calls.append((thread_id, owner))
        return self.interrupted

    def reconcile(self):
        return []


def _sandbox_manager(supervisor) -> AsyncClient:
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=supervisor,
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://sandbox_manager")


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted", [True, False])
async def test_the_sandbox_manager_answers_whether_it_stopped_a_turn(interrupted):
    supervisor = _StopSupervisor(interrupted)
    async with _sandbox_manager(supervisor) as client:
        response = await client.post(
            "/shared-sandboxes/athr_1/stop-turn",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json={"owner": "attempt:7"},
        )

    assert response.status_code == 200
    assert response.json() == {"interrupted": interrupted}
    assert supervisor.calls == [("athr_1", "attempt:7")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token", "body", "status"),
    [("wrong", {"owner": "attempt:7"}, 401), ("sandbox-manager-secret", {"owner": ""}, 422)],
)
async def test_the_sandbox_manager_takes_a_stop_only_from_the_control_plane(token, body, status):
    supervisor = _StopSupervisor(True)
    async with _sandbox_manager(supervisor) as client:
        response = await client.post(
            "/shared-sandboxes/athr_1/stop-turn",
            headers={"X-Agent-Workspace-Token": token},
            json=body,
        )

    assert response.status_code == status
    assert supervisor.calls == []


# ── the runner's stream of a stopped turn ──────────────────────────────────


class _Stream:
    """A turn that runs until an interrupt reaches the CLI, then ends cancelled."""

    def __init__(self, interrupted: threading.Event) -> None:
        self._interrupted = interrupted
        self.closed = False
        self.ended = False

    def frames(self):
        if self._interrupted.wait(timeout=10):
            yield {"kind": "result", "status": "cancelled", "native_turn_settled": True}
        self.ended = True

    def close(self):
        self.closed = True


class _FlakySupervisor:
    """A sandbox manager whose first interrupt request fails."""

    def __init__(self) -> None:
        self.interrupted = threading.Event()
        self.stream = _Stream(self.interrupted)
        self.requests = 0

    def start_shared_turn(self, *_args, **_kwargs):
        return self.stream

    def interrupt_shared(self, *_args, **_kwargs):
        self.requests += 1
        if self.requests == 1:
            raise SandboxManagerError(503, "sandbox manager restarting")
        self.interrupted.set()


def test_an_interrupt_that_did_not_land_is_sent_again(monkeypatch, caplog):
    monkeypatch.setattr(turn_stream, "_SHARED_TURN_INTERRUPT_RETRY_S", 0.05)
    # Without the retry the turn runs on until this drain gives up on it.
    monkeypatch.setattr(turn_stream, "_SHARED_TURN_INTERRUPT_DRAIN_S", 3.0)
    supervisor = _FlakySupervisor()
    control = _Control()

    with caplog.at_level(logging.WARNING, logger="cloud_agent_host.runner"):
        code, _tail, _errors, result, _reported = turn_stream._stream_shared_agent_turn(
            supervisor=supervisor,
            job=_JOB,
            control=control,
            heart=SimpleNamespace(cancel_requested=True, lease_lost=False),
            lease_token="lease",
            timeout_s=30,
        )

    assert code == 130
    assert supervisor.requests == 2
    assert result is not None and result["native_turn_settled"] is True
    assert control.events.count(_STOPPED) == 1
    failures = [
        r for r in caplog.records if r.__dict__.get("event") == "shared_turn_interrupt_failed"
    ]
    assert len(failures) == 1
    assert "status=503" in failures[0].getMessage()


class _StoppedByControlPlane:
    """The sandbox manager ended the turn on the control plane's Stop request."""

    def __init__(self) -> None:
        self.interrupted = threading.Event()
        self.interrupted.set()
        self.stream = _Stream(self.interrupted)
        self.requests = 0

    def start_shared_turn(self, *_args, **_kwargs):
        return self.stream

    def interrupt_shared(self, *_args, **_kwargs):
        self.requests += 1


class _ControlHearingTheStop(_Control):
    """The answer to the last upload carries the Stop the runner had not heard of."""

    def __init__(self, heart, stream: _Stream, stopped: bool) -> None:
        super().__init__()
        self._heart = heart
        self._stream = stream
        self._stopped = stopped

    def flush(self):
        if self._stopped and self._stream.ended:
            self._heart.cancel_requested = True


@pytest.mark.parametrize("stopped", [True, False])
def test_a_turn_ended_before_the_runner_heard_of_the_stop(stopped):
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False)
    supervisor = _StoppedByControlPlane()
    control = _ControlHearingTheStop(heart, supervisor.stream, stopped)

    code, _tail, _errors, result, _reported = turn_stream._stream_shared_agent_turn(
        supervisor=supervisor,
        job=_JOB,
        control=control,
        heart=heart,
        lease_token="lease",
        timeout_s=30,
    )

    assert code == 130
    assert result is not None
    # The runner has nothing left to interrupt.
    assert supervisor.requests == 0
    # "Stopped by you" only when the owner did stop it.
    assert (_STOPPED in control.events) is stopped


# ── settling a stopped turn ────────────────────────────────────────────────


def test_a_stop_the_cli_ended_at_its_boundary_keeps_the_chat(monkeypatch):
    frame = {"kind": "result", "status": "cancelled", "native_turn_settled": True}

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 130, frame, "claude-code"
    )

    assert result == 0
    assert len(settlements(supervisor)) == 1
    control.settle_chat_sandbox.assert_called_once()
    supervisor.abandon_shared.assert_not_called()
    control.abandon_chat_sandbox.assert_not_called()
    assert finish.call_args.args[:2] == ("cancelled", "cancelled by owner")
    # A stop is not reported as a completed turn.
    phases = [
        call.args[0].payload.get("phase")
        for call in control.append_event.call_args_list
        if call.args[0].event_type == "lifecycle"
    ]
    assert "shared_workspace_settled" not in phases


@pytest.mark.parametrize(
    ("status", "code", "said", "told"),
    [
        ("cancelled", 130, {"prompt_lost": True}, True),
        ("failed", 1, {"prompt_lost": True}, True),
        ("failed", 1, {"prompt_lost": False}, False),
        # A sandbox manager from before the field.
        ("cancelled", 130, {}, False),
        # A turn that succeeded has a number in any case.
        ("completed", 0, {"prompt_lost": True}, False),
    ],
)
def test_the_control_plane_is_told_that_the_cli_did_not_keep_the_prompt(
    monkeypatch, status, code, said, told
):
    frame = {"kind": "result", "status": status, "native_turn_settled": True, **said}
    _, control, _, _ = _run_shared_boundary_case(monkeypatch, code, frame, "claude-code")

    assert control.settle_chat_sandbox.call_args.kwargs["prompt_lost"] is told


@pytest.mark.parametrize(
    "frame",
    [
        {"kind": "result", "status": "cancelled", "native_turn_settled": False},
        {"kind": "error", "status": "cancelled", "native_turn_settled": True},
        None,
    ],
)
def test_a_stop_without_a_native_boundary_is_still_lost(monkeypatch, frame):
    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 130, frame, "claude-code"
    )

    assert result == 0
    assert settlements(supervisor) == []
    control.settle_chat_sandbox.assert_not_called()
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is True
    assert finish.call_args.args[0] == "cancelled"


# ── a Stop the control plane answers by opening no residency ───────────────


def _refused_residency(monkeypatch, renewal, *, lease_lost=False):
    """A turn whose new CLI process is refused its residency, and what the next renewal says."""
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=120.0)

    def configure(control, supervisor, _finish):
        _probe_then_replace(control, supervisor, residency={})

        def refuse(**_kwargs):
            heart.lease_lost = lease_lost
            raise LeaseLost("409 lease_lost")

        control.establish_shared_residency.side_effect = refuse
        control.heartbeat.side_effect = [renewal]

    result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=heart
    )
    control.establish_shared_residency.assert_called_once()
    control.admit_chat_turn.assert_not_called()
    assert control.abandon_chat_sandbox.call_count == 1
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert supervisor.abandon_shared.call_args.kwargs["lost"] is False
    return result, control, finish


def test_a_stop_during_preparation_ends_the_turn_when_its_residency_is_refused(monkeypatch):
    """The runner has not heard of the Stop yet: left there, the turn waits out its lease."""
    result, control, finish = _refused_residency(monkeypatch, {"cancel_requested": True})

    assert result == 0
    control.heartbeat.assert_called_once_with(120.0)
    finish.assert_called_once()
    assert finish.call_args.args[:2] == ("cancelled", "cancelled by owner")


@pytest.mark.parametrize("renewal", [{"cancel_requested": False}, LeaseLost("superseded")])
def test_a_residency_refused_without_a_stop_is_still_a_lost_lease(monkeypatch, renewal):
    result, _control, finish = _refused_residency(monkeypatch, renewal)

    assert result == 3
    finish.assert_not_called()


def test_a_lease_already_known_lost_is_not_renewed_to_look_for_a_stop(monkeypatch):
    result, control, finish = _refused_residency(
        monkeypatch, {"cancel_requested": True}, lease_lost=True
    )

    assert result == 3
    control.heartbeat.assert_not_called()
    finish.assert_not_called()


def test_a_stop_refused_before_the_workspace_has_a_base_still_ends_the_turn(monkeypatch):
    """Deleting a chat stops its turn too, and refuses the group its running mark."""
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=120.0)

    def configure(control, _supervisor, _finish):
        control.mark_chat_sandbox_running.side_effect = LeaseLost("409 lease_lost")
        control.heartbeat.return_value = {"cancel_requested": True}

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=heart
    )

    assert result == 0
    finish.assert_called_once_with("cancelled", "cancelled by owner", base_sha=None)
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is False

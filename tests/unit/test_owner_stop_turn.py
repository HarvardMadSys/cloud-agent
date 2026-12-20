"""The owner's Stop on the host: it reaches the turn at once, and the chat goes on.

The control plane hands a Stop to the sandbox manager itself, naming the
attempt it stops, so a turn waiting on its model provider is interrupted
without waiting for the runner's next heartbeat. The runner asks again when
its own interrupt does not land. A stopped turn that the CLI ended at its own
boundary is settled like any other, so the next message continues the native
session instead of finding the chat lost.
"""

from __future__ import annotations

import logging
import threading
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from tests.unit.test_agent_runner import _JOB, _Control, _run_shared_boundary_case

from cloud_agent_host.container.sandbox import ProcessBackend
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
    supervisor.settle_shared.assert_called_once()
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
    supervisor.settle_shared.assert_not_called()
    control.settle_chat_sandbox.assert_not_called()
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is True
    assert finish.call_args.args[0] == "cancelled"

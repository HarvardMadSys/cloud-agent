"""A lease that nobody can use ends, at once or when a newer activation asks for the chat.

An acquire whose runner stopped waiting still takes the lease, and nobody has its token. The
sandbox manager releases it when it sees that the runner left. When it does not see that, the next
message ends the lease: the control plane gives out a newer activation only once the older attempt
is over, so that one takes the chat, and the older token is refused from then on. Work the older
activation still has in progress keeps the chat busy.
"""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder, StartOutcome

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.supervisor.shared_session_state import SharedSessionLease
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_CHAT = "athr_source"


@pytest.fixture
def supervisor() -> SharedChatSessionSupervisor:
    return hooked_supervisor(
        StandInManager(),  # type: ignore[arg-type]
        idle_timeout_s=600,
        transport_factory=StandInTransportFactory(),
    )


def _acquire(supervisor: SharedChatSessionSupervisor, generation: int) -> SharedSessionLease:
    return supervisor.acquire(
        _spec(),
        thread_id=_CHAT,
        owner=f"attempt:{generation}",
        activation_generation=generation,
        has_settled_context=False,
        manifest=_members(),
        wait_until=0.0,
    )


def _start_turn(supervisor: SharedChatSessionSupervisor, token: str) -> Any:
    return supervisor.start_turn(_CHAT, token, prompt="work", model="m", reasoning_effort=None)


def _open(supervisor: SharedChatSessionSupervisor, token: str, residency: int = 1) -> None:
    launch = replace(
        _launch(_CHAT, native_session_id="native-source", slot=0), residency_generation=residency
    )
    supervisor.ensure_resident(_CHAT, token, launch)


def _member(supervisor: SharedChatSessionSupervisor) -> tuple[Any, Any]:
    return supervisor._state.member(_CHAT)


def test_a_newer_activation_takes_the_chat_and_the_older_token_is_refused(supervisor, caplog):
    late = _acquire(supervisor, 1)

    newer = _acquire(supervisor, 2)

    assert newer.token != late.token
    assert "shared_member_superseded_lease_released" in [
        getattr(record, "event", None) for record in caplog.records
    ]
    uses: list[Callable[[], object]] = [
        lambda: _open(supervisor, late.token),
        lambda: _start_turn(supervisor, late.token),
        lambda: supervisor.settle(_CHAT, late.token, job_id="job-1", context_status="live"),
        lambda: supervisor.abandon(_CHAT, late.token, lost=True),
    ]
    for use in uses:
        with pytest.raises(SessionLeaseLost):
            use()
    with pytest.raises(SessionBusy):
        _acquire(supervisor, 1)
    # None of that touched the newer activation.
    _open(supervisor, newer.token)
    turn = _start_turn(supervisor, newer.token)
    supervisor.complete_turn(_CHAT, newer.token, turn)
    supervisor.settle(_CHAT, newer.token, job_id="job-2", context_status="live")


def test_a_process_the_older_activation_opened_is_closed_and_a_settled_ones_is_kept(supervisor):
    first = _acquire(supervisor, 1)
    _open(supervisor, first.token)
    supervisor.complete_turn(_CHAT, first.token, _start_turn(supervisor, first.token))
    supervisor.settle(_CHAT, first.token, job_id="job-1", context_status="live")
    settled = _member(supervisor)[1].transport

    _acquire(supervisor, 2)
    third = _acquire(supervisor, 3)
    assert _member(supervisor)[1].transport is settled and settled.alive

    _open(supervisor, third.token, residency=2)
    opened = _member(supervisor)[1].transport
    _acquire(supervisor, 4)
    assert not opened.alive
    assert _member(supervisor)[1].transport is None


@pytest.mark.parametrize("work", ["turn", "start", "request", "environment", "container start"])
def test_work_in_progress_keeps_the_chat_busy(supervisor, work: str):
    older = _acquire(supervisor, 1)
    group, member = _member(supervisor)
    if work == "turn":
        _open(supervisor, older.token)
        turn = _start_turn(supervisor, older.token)
    elif work == "start":
        member.turn_lock.acquire()
    elif work == "request":
        group.operation_tokens["request"] = _CHAT
    elif work == "environment":
        with supervisor._state.lock:
            hold = group.life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)
    else:
        with supervisor._state.lock:
            start = group.life.begin_start_locked()

    with pytest.raises(SessionBusy):
        _acquire(supervisor, 2)

    # The older activation goes on as if nobody had asked.
    assert member.lease_token == older.token
    if work == "turn":
        supervisor.complete_turn(_CHAT, older.token, turn)
    elif work == "start":
        member.turn_lock.release()
    elif work == "request":
        group.operation_tokens.clear()
    elif work == "environment":
        with supervisor._state.lock:
            group.life.end_exclusive_locked(hold)
    else:
        with supervisor._state.lock:
            group.life.end_start_locked(start, StartOutcome.FAILED)
    assert _acquire(supervisor, 2).token != older.token


def _takes(lock: Any) -> bool:
    taken = lock.acquire(blocking=False)
    if taken:
        lock.release()
    return bool(taken)


@pytest.mark.parametrize("during", ["registration", "container start"])
def test_an_older_activation_that_takes_its_lease_later_is_ended_too(
    supervisor, monkeypatch, during: str
):
    """It was still waiting for the container when the newer activation asked."""
    sessions = supervisor._sessions
    owner, name = (
        (sessions._registration, "register_manifest")
        if during == "registration"
        else (sessions._lifecycle, "start_and_prove")
    )
    step = getattr(owner, name)
    older: list[SharedSessionLease] = []
    closed: list[bool] = []

    def close() -> None:
        """Closing takes seconds, so other chats must be able to take the lock meanwhile."""
        other = threading.Thread(target=lambda: closed.append(_takes(supervisor._state.lock)))
        other.start()
        other.join()

    def passed_by_the_older(*args: Any, **kwargs: Any) -> Any:
        answer = step(*args, **kwargs)
        monkeypatch.undo()
        older.append(_acquire(supervisor, 1))
        _open(supervisor, older[0].token)
        monkeypatch.setattr(_member(supervisor)[1].transport, "close", close)
        return answer

    monkeypatch.setattr(owner, name, passed_by_the_older)

    newer = _acquire(supervisor, 2)

    member = _member(supervisor)[1]
    assert member.lease_token == newer.token != older[0].token
    assert member.transport is None and closed == [True]
    with pytest.raises(SessionLeaseLost):
        _start_turn(supervisor, older[0].token)


def test_a_lease_in_an_older_generation_of_the_group_is_left_to_registration(supervisor):
    """Registration replaces such a group only when no process is left that can write to it."""
    older = _acquire(supervisor, 1)
    _open(supervisor, older.token)
    process = _member(supervisor)[1].transport

    with pytest.raises(SessionBusy, match="older generation"):
        supervisor.acquire(
            replace(_spec(), generation=2),
            thread_id=_CHAT,
            owner="attempt:2",
            activation_generation=2,
            has_settled_context=False,
            manifest=_members(),
            wait_until=0.0,
        )

    assert _member(supervisor)[1].lease_token == older.token and process.alive


def test_another_attempt_of_the_same_activation_does_not_take_the_lease(supervisor):
    lease = _acquire(supervisor, 2)
    with pytest.raises(SessionBusy, match="already has an active turn"):
        supervisor.acquire(
            _spec(),
            thread_id=_CHAT,
            owner="attempt:other",
            activation_generation=2,
            has_settled_context=False,
            manifest=_members(),
            wait_until=0.0,
        )
    assert _member(supervisor)[1].lease_token == lease.token


def test_a_turn_the_older_activation_is_starting_is_refused_before_its_prompt(
    supervisor, monkeypatch
):
    """The takeover may fall between its lease check and its hold on the member."""
    older = _acquire(supervisor, 1)
    _open(supervisor, older.token)
    _group, member = _member(supervisor)
    transport = member.transport
    sent: list[str] = []
    monkeypatch.setattr(transport, "start_turn", lambda **turn: sent.append(turn["prompt"]))
    taken: list[SharedSessionLease] = []
    lock = member.turn_lock

    class _TakenOverFirst:
        def acquire(self, *args: Any, **kwargs: Any) -> bool:
            if not taken:
                taken.append(_acquire(supervisor, 2))
            return lock.acquire(*args, **kwargs)

        def release(self) -> None:
            lock.release()

        def locked(self) -> bool:
            return lock.locked()

    member.turn_lock = _TakenOverFirst()
    with pytest.raises(SessionLeaseLost):
        _start_turn(supervisor, older.token)
    assert sent == [] and member.lease_token == taken[0].token


def _acquire_message(generation: int) -> dict[str, Any]:
    spec = _spec()
    return {
        "origin_thread_id": spec.thread_id,
        "sandbox_id": spec.sandbox_id,
        "generation": spec.generation,
        "runtime_id": spec.runtime_id,
        "runtime_version": spec.runtime_version,
        "sandbox_image_digest": spec.sandbox_image_digest,
        "resident_slot_capacity": spec.resident_slot_capacity,
        "members": [asdict(member) for member in _members()],
        "owner": f"attempt:{generation}",
        "activation_generation": generation,
    }


async def _post_acquire(app: Any, message: dict[str, Any], *, caller_gone: bool) -> int:
    """Send one acquire; ``caller_gone`` closes its connection before the answer."""
    body = json.dumps(message).encode()
    received: list[dict[str, Any]] = [{"type": "http.request", "body": body, "more_body": False}]
    if caller_gone:
        received.append({"type": "http.disconnect"})
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        if not received:
            await asyncio.Event().wait()
        return received.pop(0)

    async def send(event: dict[str, Any]) -> None:
        sent.append(event)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": f"/shared-sandboxes/{_CHAT}/acquire",
        "raw_path": f"/shared-sandboxes/{_CHAT}/acquire".encode(),
        "query_string": b"",
        "headers": [
            (b"content-type", b"application/json"),
            (b"x-agent-workspace-token", b"sandbox-manager-secret"),
        ],
        "client": ("127.0.0.1", 1),
        "server": ("sandbox_manager", 80),
    }
    await app(scope, receive, send)
    return int(sent[0]["status"])


@pytest.mark.asyncio
@pytest.mark.parametrize("caller_gone", [True, False])
async def test_a_lease_nobody_waits_for_is_released_at_once(supervisor, caller_gone: bool):
    first = _acquire(supervisor, 1)
    _open(supervisor, first.token)
    supervisor.complete_turn(_CHAT, first.token, _start_turn(supervisor, first.token))
    supervisor.settle(_CHAT, first.token, job_id="job-1", context_status="live")
    group, member = _member(supervisor)
    process = member.transport

    status = await _post_acquire(
        manager_app(supervisor), _acquire_message(2), caller_gone=caller_gone
    )

    assert status == 200
    assert (member.lease_token is None) is caller_gone
    # Its container may stop for inactivity again, and its process waits for the next turn.
    assert (group.idle_deadline is not None) is caller_gone
    assert member.transport is process and process.alive

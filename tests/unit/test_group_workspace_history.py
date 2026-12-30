"""Which state of the workspace a run begins with, and who waits for whom."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import threading
import time
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _question_activation, _spec

from cloud_agent.schemas.file_restores import EndedFileRestore
from cloud_agent_host.container.chat_sandbox_writers import WritersStillStopped
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError
from cloud_agent_host.drivers import CommandsLeft
from cloud_agent_host.member_setup import history_program
from cloud_agent_host.session_lifecycle import (
    RunsNotEnded,
    SessionBusy,
    SessionInTransition,
    SessionLeaseLost,
)
from cloud_agent_host.subscription_sign_in import member_login_dir
from cloud_agent_host.supervisor import group_history, workspace_history
from cloud_agent_host.supervisor.group_history import GroupHistory
from cloud_agent_host.supervisor.group_stop import detach_members_locked
from cloud_agent_host.supervisor.unresumed_writers import freeze_writers
from cloud_agent_host.workspace_history import program, restoring
from cloud_agent_host.workspace_history.guest_files import HistoryError

_SOURCE, _PEER = "athr_source", "athr_peer"
#: Only a test that fails waits this long. A busy disk can hold up the real program for seconds.
_WAIT_S = 60


_NONE = {"count": 0, "paths": []}
_HEARD = {"since": 0, "until": 0}


class _Program:
    """Stands in for the program in the sandbox. ``fails`` is what it raises next, if anything."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fails: Exception | None = None
        self.gate = threading.Event()
        self.gate.set()
        self.entered = threading.Event()

    def __call__(self, _manager: Any, _spec: Any, command: str, **request: Any) -> dict[str, Any]:
        self.calls.append((command, request))
        number = len(self.calls)
        self.entered.set()
        assert self.gate.wait(_WAIT_S)
        if self.fails is not None:
            raise self.fails
        if command == "restore":
            return {
                "before": f"before-{number}",
                "now": f"now-{number}",
                **dict.fromkeys(("returns", "changes", "goes", "left_alone"), _NONE),
                "unequal": [],
                "ended_restores": [],
                "heard": _HEARD,
            }
        return {
            "point": f"point-{number}",
            "files": 1,
            "read": 1,
            "bytes": 1,
            "ended_restores": [],
            "heard": _HEARD,
        }

    @property
    def commands(self) -> list[str]:
        return [command for command, _request in self.calls]


class _Chat:
    """A group of two members, the first of which holds a lease and its CLI."""

    def __init__(self) -> None:
        self.manager, self.supervisor, lease = _question_activation()
        self.token = lease.token
        self.program = _Program()
        self.history = self.supervisor.history
        self.history._program = self.program
        self.turns = 1

    @property
    def group(self) -> Any:
        return self.supervisor.state.members[_SOURCE]

    def acquire(self, thread_id: str = _SOURCE, *, same_cli: bool = False) -> str:
        self.turns += 1
        token = self.supervisor.acquire(
            _spec(),
            thread_id=thread_id,
            owner=f"attempt:{self.turns}",
            activation_generation=self.turns,
            has_settled_context=True,
            manifest=_members(),
        ).token
        slot = 0 if thread_id == _SOURCE else 1
        native = "native-source" if thread_id == _SOURCE else "native-peer"
        launch = replace(
            _launch(thread_id, native_session_id=native, slot=slot),
            residency_generation=1 if same_cli else self.turns,
        )
        self.supervisor.ensure_resident(thread_id, token, launch)
        return token

    def point(
        self,
        thread_id: str = _SOURCE,
        token: str | None = None,
        *,
        changed: bool = False,
        **asked: Any,
    ) -> dict[str, Any]:
        return self.history.point_for_run(
            thread_id, token or self.token, changed=changed, most_points=20, **asked
        )

    def run_a_turn(self, left: CommandsLeft, token: str | None = None) -> None:
        turn = self.supervisor.start_turn(
            _SOURCE,
            token or self.token,
            prompt="work",
            model=None,
            reasoning_effort=None,
        )
        turn.left = left
        self.supervisor.complete_turn(_SOURCE, token or self.token, turn)

    def settle(self, thread_id: str = _SOURCE, token: str | None = None) -> None:
        self.supervisor.settle(
            thread_id, token or self.token, job_id=f"ajob_{self.turns}", context_status="live"
        )

    def until_saved(self) -> None:
        state = self.supervisor.state
        with state.lock:
            assert state.condition.wait_for(lambda: not self.group.history.running, _WAIT_S)


@pytest.fixture
def chat() -> _Chat:
    return _Chat()


def test_the_first_run_is_saved_before_its_prompt_and_the_next_one_when_it_ends(
    chat: _Chat,
) -> None:
    assert chat.point() == {"point": "point-1", "reason": None}
    assert chat.program.calls[0][1]["seconds"] == workspace_history.FIRST_CAPTURE_S
    chat.settle()
    chat.until_saved()
    assert chat.program.commands == ["capture", "capture"]

    # Nothing used the workspace since, so the next run waits for nothing.
    assert chat.point(token=chat.acquire()) == {
        "point": "point-2",
        "reason": None,
    }
    assert len(chat.program.calls) == 2
    assert chat.program.calls[1][1]["seconds"] == workspace_history.CAPTURE_S


def test_a_run_that_starts_at_once_waits_for_the_point_being_made(chat: _Chat) -> None:
    chat.point()
    chat.program.entered.clear()
    chat.program.gate.clear()
    chat.settle()
    assert chat.program.entered.wait(_WAIT_S)
    # It is given its sandbox meanwhile; only its prompt waits.
    token = chat.acquire()
    answers: list[dict[str, Any]] = []
    asking = threading.Thread(target=lambda: answers.append(chat.point(token=token)))
    asking.start()
    asking.join(0.1)
    assert asking.is_alive()
    chat.program.gate.set()
    asking.join(_WAIT_S)
    assert answers == [{"point": "point-2", "reason": None}]


@pytest.mark.parametrize("use", ["terminal", "write", "run"])
def test_a_point_is_made_anew_once_something_used_the_workspace(chat: _Chat, use: str) -> None:
    chat.point()
    chat.settle()
    chat.until_saved()
    if use == "terminal":
        token, _ = chat.supervisor.terminal_opened(_SOURCE)
        chat.supervisor.terminal_closed(_SOURCE, token)
    elif use == "write":
        token, _ = chat.supervisor.operation_opened(_SOURCE)
        chat.supervisor.operation_closed(_SOURCE, token)
    answer = chat.point(token=chat.acquire(), changed=use == "run")
    assert answer["point"] == "point-3"


def test_reading_the_workspace_leaves_its_point_as_it_is(chat: _Chat) -> None:
    chat.point()
    chat.settle()
    chat.until_saved()
    token, _ = chat.supervisor.operation_opened(_SOURCE, reads_only=True)
    chat.supervisor.operation_closed(_SOURCE, token)
    assert chat.point(token=chat.acquire())["point"] == "point-2"


def test_a_point_made_while_something_wrote_is_not_used_again(chat: _Chat) -> None:
    chat.point()
    chat.program.entered.clear()
    chat.program.gate.clear()
    chat.settle()
    assert chat.program.entered.wait(_WAIT_S)
    token, _ = chat.supervisor.operation_opened(_SOURCE)
    chat.supervisor.operation_closed(_SOURCE, token)
    chat.program.gate.set()
    chat.until_saved()
    assert chat.point(token=chat.acquire())["point"] == "point-3"


def test_an_open_terminal_is_saved_with_each_run_and_not_after_it(chat: _Chat) -> None:
    chat.point()
    chat.supervisor.terminal_opened(_SOURCE)
    chat.settle()
    chat.until_saved()
    assert len(chat.program.calls) == 1
    assert chat.point(token=chat.acquire())["point"] == "point-2"


def test_commands_a_run_left_may_write_until_their_cli_ends(chat: _Chat) -> None:
    chat.point()
    chat.run_a_turn(CommandsLeft.ALL)
    chat.settle()
    chat.until_saved()
    assert chat.program.commands == ["capture"]
    token = chat.acquire(same_cli=True)
    assert chat.point(token=token)["point"] == "point-2"
    # A run that is stopped reports none of its own, and may leave those of the run before.
    chat.run_a_turn(CommandsLeft.NONE, token)
    chat.settle(token=token)
    chat.until_saved()
    assert chat.program.commands == ["capture"] * 2

    token = chat.acquire()
    chat.point(token=token)
    chat.settle(token=token)
    chat.until_saved()
    assert chat.program.commands == ["capture"] * 4


def test_a_run_beside_another_has_no_point_and_the_last_to_end_makes_one(chat: _Chat) -> None:
    chat.point()
    peer = chat.acquire(_PEER)
    assert chat.point(_PEER, peer) == {
        "point": None,
        "reason": "other_run",
    }
    chat.settle()
    chat.until_saved()
    # The peer's run goes on, and may be in the middle of a commit.
    assert len(chat.program.calls) == 1
    chat.settle(_PEER, peer)
    chat.until_saved()
    assert chat.program.commands == ["capture", "capture"]


def test_of_two_runs_that_start_together_the_first_to_ask_gets_the_point(chat: _Chat) -> None:
    peer = chat.acquire(_PEER)
    chat.program.gate.clear()
    answers: dict[str, dict[str, Any]] = {}
    first = threading.Thread(target=lambda: answers.update(source=chat.point()))
    first.start()
    assert chat.program.entered.wait(_WAIT_S)
    second = threading.Thread(target=lambda: answers.update(peer=chat.point(_PEER, peer)))
    second.start()
    second.join(0.1)
    # The second may not write yet: the first one's point is still being made.
    assert second.is_alive()
    chat.program.gate.set()
    first.join(_WAIT_S)
    second.join(_WAIT_S)
    assert answers == {
        "source": {"point": "point-1", "reason": None},
        "peer": {"point": None, "reason": "other_run"},
    }


def test_captures_that_fail_never_fail_the_run_and_pause_after_three(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat.program.fails = HistoryError("timed_out", "")
    assert chat.point() == {"point": None, "reason": "timed_out"}
    chat.program.fails = SandboxError("docker is away")
    for _ in range(2):
        assert chat.point()["reason"] == "failed"
    assert chat.point()["reason"] == "stopped"
    chat.settle()
    chat.until_saved()
    assert len(chat.program.calls) == 3

    chat.program.fails = None
    later = time.monotonic() + group_history.RETRY_S
    monkeypatch.setattr(workspace_history.time, "monotonic", lambda: later)
    assert chat.point(token=chat.acquire())["point"] == "point-4"


def test_a_capture_that_a_stop_of_the_sandbox_ended_is_no_miss(chat: _Chat) -> None:
    program = chat.program

    def stopped(*args: Any, **request: Any) -> dict[str, Any]:
        with chat.supervisor.state.lock:
            chat.group.life.advance_generation_locked()
        program.fails = HistoryError("failed", "")
        return program(*args, **request)

    chat.history._program = stopped
    for _ in range(4):
        assert chat.point()["reason"] == "failed"


def test_a_preview_and_a_run_wait_for_each_other(chat: _Chat) -> None:
    chat.program.gate.clear()
    preview = threading.Thread(target=lambda: chat.history.compare_with_point(_SOURCE, "p"))
    preview.start()
    assert chat.program.entered.wait(_WAIT_S)
    answers: list[dict[str, Any]] = []
    asking = threading.Thread(target=lambda: answers.append(chat.point()))
    asking.start()
    asking.join(0.1)
    assert asking.is_alive()
    assert chat.program.commands == ["compare"]
    chat.program.gate.set()
    preview.join(_WAIT_S)
    asking.join(_WAIT_S)
    assert answers == [{"point": "point-2", "reason": None}]


def test_a_freeze_of_the_writers_waits_for_a_capture(chat: _Chat) -> None:
    """The capture runs as one of the users a freeze stops."""
    chat.program.gate.clear()
    asking = threading.Thread(target=chat.point)
    asking.start()
    assert chat.program.entered.wait(_WAIT_S)
    freezing = threading.Thread(
        target=lambda: freeze_writers(
            chat.supervisor.state,
            chat.group,
            chat.group.spec,
            slots=[0],
            expected_container_id=chat.group.inspection.container_id,
        )
    )
    freezing.start()
    freezing.join(0.1)
    assert freezing.is_alive()
    assert ("freeze", (0,)) not in chat.manager.events
    chat.program.gate.set()
    asking.join(_WAIT_S)
    freezing.join(_WAIT_S)
    assert ("freeze", (0,)) in chat.manager.events


def test_a_stop_of_the_sandbox_ends_what_was_writing(chat: _Chat) -> None:
    chat.supervisor.terminal_opened(_SOURCE)
    chat.group.history.opened(group_history.SERVICES)
    before = chat.group.history.uses
    with chat.supervisor.state.lock:
        detach_members_locked(chat.group, "requested")
    assert chat.group.history.changing == set()
    assert chat.group.history.uses > before


def test_a_run_that_never_asked_makes_the_point_before_it_useless(chat: _Chat) -> None:
    """It may have written while it prepared, or prompted where points were just turned on."""
    _settled(chat)
    chat.supervisor.abandon(_SOURCE, chat.acquire(), lost=False)
    token = chat.acquire()
    calls = len(chat.program.calls)
    chat.point(token=token)
    assert len(chat.program.calls) == calls + 1
    chat.settle(token=token)
    chat.until_saved()

    token = chat.acquire()
    calls = len(chat.program.calls)
    chat.run_a_turn(CommandsLeft.NONE, token)
    chat.settle(token=token)
    chat.until_saved()
    # Nor is anything saved after it: an admin may have turned the points off.
    assert len(chat.program.calls) == calls
    chat.point(token=chat.acquire())
    assert len(chat.program.calls) == calls + 1


def test_a_point_from_before_another_run_prepares_is_made_anew(chat: _Chat) -> None:
    _settled(chat)
    chat.acquire(_PEER)
    calls = len(chat.program.calls)
    chat.point(token=chat.acquire())
    assert len(chat.program.calls) == calls + 1


def test_a_run_that_began_during_a_capture_leaves_it_without_a_point(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspace_history, "WAIT_S", 0.05)
    peer = chat.acquire(_PEER)
    chat.program.gate.clear()
    answers: list[dict[str, Any]] = []
    asking = threading.Thread(target=lambda: answers.append(chat.point()))
    asking.start()
    assert chat.program.entered.wait(_WAIT_S)
    assert chat.point(_PEER, peer) == {
        "point": None,
        "reason": "busy",
    }
    chat.program.gate.set()
    asking.join(_WAIT_S)
    assert answers == [{"point": None, "reason": "other_run"}]


def test_a_preview_that_waits_gives_way_to_a_restore(chat: _Chat) -> None:
    point = _settled(chat)
    chat.program.entered.clear()
    chat.program.gate.clear()
    refused: list[Exception] = []

    def preview() -> None:
        token, _ = chat.supervisor.operation_opened(_SOURCE, reads_only=True)
        try:
            chat.history.compare_with_point(_SOURCE, point)
        except SessionBusy as exc:
            refused.append(exc)
        finally:
            chat.supervisor.operation_closed(_SOURCE, token)

    previews = [threading.Thread(target=preview) for _ in range(2)]
    previews[0].start()
    assert chat.program.entered.wait(_WAIT_S)
    previews[1].start()
    restoring = threading.Thread(
        target=lambda: chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
    )
    restoring.start()
    # The second one stops waiting as soon as the restore holds the workspace.
    previews[1].join(_WAIT_S)
    assert len(refused) == 1
    chat.program.gate.set()
    restoring.join(_WAIT_S)
    previews[0].join(_WAIT_S)
    assert chat.program.commands[-2:] == ["compare", "restore"]


def test_what_a_terminal_writes_as_a_restore_ends_is_a_use(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    point = _settled(chat)
    terminal, _ = chat.supervisor.terminal_opened(_SOURCE)
    thaw = chat.manager.thaw_shared_writers

    def thawed(*args: Any, **kwargs: Any) -> Any:
        answer = thaw(*args, **kwargs)
        chat.supervisor.terminal_closed(_SOURCE, terminal)
        return answer

    monkeypatch.setattr(chat.manager, "thaw_shared_writers", thawed)
    chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
    assert chat.group.history.current(chat.group.inspection.container_id) is None


def test_a_run_that_lost_its_lease_is_told_so(chat: _Chat) -> None:
    with pytest.raises(SessionLeaseLost):
        chat.point(token="stale")


def test_a_group_whose_runs_ask_for_no_point_is_never_saved(chat: _Chat) -> None:
    chat.settle()
    chat.until_saved()
    assert chat.program.calls == []


def test_the_room_of_a_history_follows_the_sandboxs_own_limit() -> None:
    mib = 1024 * 1024
    assert workspace_history.most_bytes(0) == 512 * mib
    assert workspace_history.most_bytes(1000) == 250 * mib
    assert workspace_history.most_bytes(100_000) == 512 * mib


def _settled(chat: _Chat) -> str:
    point = chat.point()["point"]
    chat.settle()
    chat.until_saved()
    return point


def test_a_restore_holds_the_workspace_and_its_result_is_the_next_runs_point(chat: _Chat) -> None:
    point = _settled(chat)
    held: list[object] = []
    program = chat.program

    def restoring(*args: Any, **request: Any) -> dict[str, Any]:
        with chat.supervisor.state.lock:
            held.append(chat.group.life.exclusive.kind.value)
        with pytest.raises(SessionInTransition):
            chat.supervisor.operation_opened(_SOURCE)
        return program(*args, **request)

    chat.history._program = restoring
    done = chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)

    assert held == ["history"]
    assert chat.program.calls[-1][1]["id"] == "r1"
    assert chat.group.life.exclusive is None
    chat.history._program = program
    assert chat.point(token=chat.acquire())["point"] == done["now"]


def test_a_repeated_restore_is_answered_and_its_result_is_no_runs_point(chat: _Chat) -> None:
    point = _settled(chat)
    done = chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
    token = chat.acquire()
    chat.point(token=token)
    calls = len(chat.program.calls)
    # Even while a run goes on, which would refuse a new one.
    assert chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1) == {
        **done,
        "repeated": True,
    }
    assert len(chat.program.calls) == calls
    chat.settle(token=token)
    chat.until_saved()

    # A host that restarted asks the program, which says that it did this one before.
    chat.group.history.last_restore = None
    program = chat.program
    chat.history._program = lambda *args, **request: {
        **program(*args, **request),
        "now": "old",
        "repeated": True,
    }
    chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
    chat.history._program = program
    assert chat.point(token=chat.acquire())["point"] != "old"


def test_a_run_after_an_unanswered_restore_asks_the_program_though_it_has_a_point(
    chat: _Chat,
) -> None:
    _settled(chat)
    calls = len(chat.program.calls)
    token = chat.acquire()
    assert "restores" not in chat.point(token=token, asked_until=5)
    assert len(chat.program.calls) == calls
    chat.point(token=token, asked_until=5, unanswered=True)
    command, request = chat.program.calls[-1]
    assert (len(chat.program.calls), command, request["asked_until"]) == (calls + 1, "capture", 5)
    # A new container's program does not know what the one before it did.
    told = group_history.ToldRestores([{"id": "r1"}], {"since": 1, "until": 5})
    chat.group.history.told = ("another container", told)
    chat.group.history.retry_at = float("inf")
    answer = chat.point(token=token, unanswered=True)
    assert (answer["restores"], answer["heard"]) == ([], None)


def test_a_restore_waits_for_requests_and_is_refused_while_a_run_goes_on(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(RunsNotEnded, match="runs"):
        chat.history.restore_point(_SOURCE, "p", request_id="r1", asked_at=1)
    point = _settled(chat)
    token, _ = chat.supervisor.operation_opened(_SOURCE, reads_only=True)
    done: list[dict[str, Any]] = []
    restoring = threading.Thread(
        target=lambda: done.append(
            chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
        )
    )
    restoring.start()
    restoring.join(0.1)
    assert restoring.is_alive()
    chat.supervisor.operation_closed(_SOURCE, token)
    restoring.join(_WAIT_S)
    assert len(done) == 1

    monkeypatch.setattr(workspace_history, "DRAIN_S", 0.05)
    chat.supervisor.operation_opened(_SOURCE, reads_only=True)
    with pytest.raises(SessionBusy, match="in use"):
        chat.history.restore_point(_SOURCE, point, request_id="r2", asked_at=2)
    assert chat.group.life.exclusive is None


def test_a_restore_waits_until_a_lost_run_and_its_commands_have_ended(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    point = _settled(chat)
    token = chat.acquire()
    chat.supervisor.start_turn(_SOURCE, token, prompt="work", model=None, reasoning_effort=None)
    member = chat.group.members[_SOURCE]
    order: list[str] = []
    transport = member.transport
    closes = transport.close

    def restore(request_id: str) -> dict[str, Any]:
        return chat.history.restore_point(_SOURCE, point, request_id=request_id, asked_at=1)

    def close() -> None:
        # The lease is gone, and the CLI may still finish an edit.
        assert member.lease_token is None
        with pytest.raises(RunsNotEnded, match="runs"):
            restore("r1")
        closes()
        order.append("closed")

    monkeypatch.setattr(transport, "close", close)
    # The host has not heard yet that the control plane gave the run up.
    with pytest.raises(RunsNotEnded, match="runs"):
        restore("r1")
    chat.supervisor.abandon(_SOURCE, token, lost=True)

    def reap(_spec: Any, *, slot_id: int, login_dir: str, only_look: bool, **_user: Any) -> None:
        assert chat.group.life.exclusive is not None
        # A stopped process could not clean up before its end.
        assert (chat.manager.events[-1][0] == "freeze") is only_look
        assert login_dir == member_login_dir(slot_id, _SOURCE)
        order.append(f"{'looked at' if only_look else 'reaped'} {slot_id}")
        if refuses == [only_look]:
            raise SandboxError("a command survived")

    monkeypatch.setattr(chat.manager, "reap_lost_member", reap, raising=False)
    calls, refuses = len(chat.program.calls), [False]
    for looks in (False, True):
        refuses[:] = [looks]
        with pytest.raises(HistoryError) as failed:
            restore("r2")
        assert failed.value.code == "not_started"
        assert "slot=0" in caplog.text
        caplog.clear()
    assert len(chat.program.calls) == calls
    assert order == ["closed", "reaped 0", "reaped 0", "looked at 0"]
    # While another chat has the slot, what runs there is its own.
    peer = chat.group.members[_PEER]
    peer.resident_slot_id = 0
    assert restore("r2")["now"]
    assert len(order) == 4
    peer.resident_slot_id = 1
    refuses.clear()
    assert restore("r3")["now"]
    assert order[4:] == ["reaped 0", "looked at 0"]
    # Nothing was left, and a lost chat gets no other run.
    assert restore("r4")["now"]
    assert len(order) == 6


def test_what_a_lost_run_left_is_ended_once_no_program_of_the_history_runs(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such a program runs as a member, and would be ended too."""
    point = _settled(chat)
    chat.group.members[_SOURCE].lose()
    during: list[bool] = []
    monkeypatch.setattr(
        chat.manager,
        "reap_lost_member",
        lambda _spec, **_who: during.append(chat.group.history.running),
        raising=False,
    )
    chat.program.entered.clear()
    chat.program.gate.clear()
    preview = threading.Thread(target=lambda: chat.history.compare_with_point(_SOURCE, point))
    preview.start()
    assert chat.program.entered.wait(_WAIT_S)
    restoring = threading.Thread(
        target=lambda: chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
    )
    restoring.start()
    restoring.join(0.1)
    assert during == []
    chat.program.gate.set()
    preview.join(_WAIT_S)
    restoring.join(_WAIT_S)
    assert during == [False, False]


def test_a_restore_is_refused_until_the_last_close_of_the_process_is_done(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    point = _settled(chat)
    member = chat.group.members[_SOURCE]
    closes = member.transport.close
    refused: list[int] = []

    def close() -> None:
        # Another call that was closing it ends first.
        with chat.supervisor.state.lock:
            member.lost_run_closes += 1
        chat.supervisor._sessions._lost_run_closed(member)
        with pytest.raises(SessionBusy, match="runs"):
            chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
        refused.append(member.lost_run_closes)
        closes()

    monkeypatch.setattr(member.transport, "close", close)
    chat.supervisor.residency_lost(_SOURCE, generation=member.residency_generation)
    assert refused == [1]
    assert chat.history.restore_point(_SOURCE, point, request_id="r2", asked_at=2)["now"]


def test_what_a_run_wrote_before_it_was_given_up_is_in_the_next_point(chat: _Chat) -> None:
    chat.point()
    chat.settle()
    chat.until_saved()
    chat.turns += 1
    # The peer's workspace is prepared, and its run ends before it asks for a point.
    chat.supervisor.acquire(
        _spec(),
        thread_id=_PEER,
        owner=f"attempt:{chat.turns}",
        activation_generation=chat.turns,
        has_settled_context=True,
        manifest=_members(),
    )
    lost = [_members()[0], replace(_members()[1], context_status="lost")]
    chat.supervisor.register_manifest(_spec(), lost)
    assert chat.group.members[_PEER].lease_token is None
    assert chat.point(token=chat.acquire())["point"] == "point-3"


def test_a_lease_taken_before_the_cli_started_ends_once_the_chat_is_known_to_be_lost() -> None:
    supervisor = hooked_supervisor(StandInManager(), transport_factory=StandInTransportFactory())
    lost = [replace(_members()[0], context_status="lost"), _members()[1]]
    lease = supervisor.acquire(
        _spec(),
        thread_id=_SOURCE,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    member = supervisor.state.members[_SOURCE].members[_SOURCE]
    supervisor.register_manifest(_spec(), _members())
    assert member.lease_token == lease.token
    # Its process or its turn is being started: the attempt is still at work.
    with member.turn_lock:
        supervisor.register_manifest(_spec(), lost)
        assert member.lease_token == lease.token
    supervisor.register_manifest(_spec(), lost)
    assert (member.lease_token, member.context_status) == (None, "lost")

    # A run whose process started is ended by its residency.
    token = supervisor.acquire(
        _spec(),
        thread_id=_PEER,
        owner="attempt:2",
        activation_generation=2,
        has_settled_context=True,
        manifest=lost,
    ).token
    launch = _launch(_PEER, native_session_id="native-peer", slot=1)
    supervisor.ensure_resident(_PEER, token, launch)
    supervisor.register_manifest(_spec(), [lost[0], replace(lost[1], context_status="lost")])
    assert supervisor.state.members[_PEER].members[_PEER].lease_token == token


@pytest.mark.parametrize("step", ["freeze", "program", "thaw"])
def test_a_restore_that_fails_lets_the_workspace_go(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    point = _settled(chat)
    thawed: list[str] = []

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise WritersStillStopped("stuck", manifest="m")

    monkeypatch.setattr(
        chat.manager, "thaw_shared_writers", lambda *_a, manifest, **_k: thawed.append(manifest)
    )
    if step == "program":
        chat.program.fails = HistoryError("unknown_point", "")
    else:
        monkeypatch.setattr(chat.manager, f"{step}_shared_writers", fail)
    # Only what fails after the program ran leaves open what became of the files.
    failure = SandboxError if step == "thaw" else HistoryError
    with pytest.raises(failure) as failed:
        chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
    if step == "freeze":
        assert failed.value.code == "not_started"
    assert chat.group.life.exclusive is None
    assert len(thawed) == (step == "program")
    chat.program.fails = None
    calls = len(chat.program.calls)
    monkeypatch.undo()
    chat.point(token=chat.acquire())
    # After a thaw that failed the restore itself is done, and its result is known.
    assert len(chat.program.calls) == calls + (step != "thaw")


@pytest.mark.parametrize("ends", ["killed", "unheard", "used since"])
@pytest.mark.parametrize("restarted", [True, False])
def test_the_next_run_brings_the_end_of_a_restore_without_an_answer(
    chat: _Chat, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str, restarted: bool
) -> None:
    """With the real program. The control plane learns how to undo the restore from the run."""
    file = tmp_path / "workspace" / "a"
    file.parent.mkdir()

    def real(_manager: Any, _spec: Any, command: str, **request: Any) -> dict[str, Any]:
        limits = {"seconds": max(request.pop("seconds"), _WAIT_S)}
        folders = {"workspace": str(file.parent), "store": str(tmp_path / "store")}
        request["container_id"] = request.pop("expected_container_id")
        return program.run({"command": command, "limits": limits, **folders, **request})

    def breaks(*args: Any, **request: Any) -> dict[str, Any]:
        with monkeypatch.context() as patch, contextlib.suppress(KeyboardInterrupt):
            if ends != "unheard":
                patch.setattr(restoring, "_apply", _killed)
            real(*args, **request)
        raise HistoryError("failed", "the workspace history gave no answer")

    chat.history._program = real
    file.write_text("old")
    point = _settled(chat)
    file.write_text("an hour of work")
    chat.group.history.use()
    chat.history._program = breaks
    with pytest.raises(HistoryError):
        chat.history.restore_point(_SOURCE, point, request_id="r1", asked_at=1)
    if ends == "used since":
        file.write_text("more work")
    if restarted:
        chat.group.history = GroupHistory()

    chat.history._program = real
    token = chat.acquire()
    answer = chat.point(token=token, asked_until=100, unanswered=True)
    (told,) = answer["restores"]
    assert answer["heard"]["until"] == 100

    restore = EndedFileRestore.model_validate(told)
    assert (restore.id, restore.changes.paths) == ("r1", [] if ends == "used since" else ["a"])
    assert restore.error == ("unfinished_restore" if ends == "used since" else None)
    assert file.read_text() == ("more work" if ends == "used since" else "old")
    # The control plane may not have had it, although the prompt was sent: this turn may have gone
    # on without the answer, or an older control plane may not read it. So the next run says it again.
    chat.run_a_turn(CommandsLeft.NONE, token)
    chat.settle(token=token)
    chat.until_saved()
    token = chat.acquire()
    again = chat.point(token=token, asked_until=200, unanswered=True)
    assert (again["restores"], again["heard"]["until"]) == ([told], 200)
    chat.settle(token=token)
    chat.until_saved()
    chat.group.history = GroupHistory()
    chat.history.restore_point(_SOURCE, restore.before, request_id="r2", asked_at=201)
    assert file.read_text() == "an hour of work"


def _killed(*_args: Any) -> None:
    raise KeyboardInterrupt


# --- the program itself ---


def test_the_installed_program_is_the_same_every_time_and_runs_by_itself(tmp_path: Any) -> None:
    content = history_program.program_archive.__wrapped__()
    assert content == history_program.program_archive()
    names = zipfile.ZipFile(io.BytesIO(content)).namelist()
    assert "cloud_agent_host/workspace_history/program.py" in names
    program = tmp_path / "history.pyz"
    program.write_bytes(content)
    # In memory: the program waits until all that the machine writes to this filesystem is there.
    with tempfile.TemporaryDirectory(dir="/dev/shm") as memory:
        workspace = Path(memory, "workspace")
        workspace.mkdir()
        request = {
            "command": "capture",
            "workspace": str(workspace),
            "store": str(Path(memory, "store")),
        }
        done = subprocess.run(
            ["python3", "-I", str(program), json.dumps(request)], capture_output=True, text=True
        )
    assert (done.returncode, done.stderr) == (0, "")
    assert json.loads(done.stdout)["files"] == 0


class _Execs:
    """A manager whose execs answer what the test says."""

    def __init__(self, stdout: bytes, returncode: int, runtime: str) -> None:
        self.backend = SimpleNamespace(runtime=runtime)
        self.commands = self
        self.result = subprocess.CompletedProcess([], returncode, stdout, b"")
        self.asked: list[dict[str, Any]] = []

    def exec_capture(self, _spec: Any, argv: list[str], **kwargs: Any) -> Any:
        self.asked.append({"argv": argv, **kwargs})
        return self.result


def _ask(
    monkeypatch: pytest.MonkeyPatch, stdout: bytes, returncode: int = 0, runtime: str = "runc"
) -> tuple[_Execs, dict[str, Any]]:
    monkeypatch.setattr(history_program, "install_once", lambda *_args: None)
    execs = _Execs(stdout, returncode, runtime)
    answer = history_program.run_history(
        execs,  # type: ignore[arg-type]
        _spec(),
        "capture",
        seconds=5,
        expected_container_id="c",
        most_points=7,
    )
    return execs, answer


@pytest.mark.parametrize(("runtime", "threads"), [("runc", 1), (KATA_RUNTIME, 4)])
def test_the_program_runs_as_the_sandbox_user_within_its_time(
    monkeypatch: pytest.MonkeyPatch, runtime: str, threads: int
) -> None:
    execs, answer = _ask(monkeypatch, b'{"point": "p"}', runtime=runtime)
    assert answer == {"point": "p"}
    (asked,) = execs.asked
    # No other user is named: the exec's own is the sandbox user, as which no agent runs.
    assert "user_uid" not in asked
    # The program is gone before the host stops waiting for it.
    assert asked["timeout_s"] == 20
    assert json.loads(asked["argv"][-1]) == {
        "command": "capture",
        "ends_after": 15,
        "workspace": "/workspace",
        "store": "/home/agent/.workspace-history",
        "container_id": "c",
        "threads": threads,
        "limits": {"seconds": 5},
        "most_points": 7,
    }


def test_a_restore_in_a_workspace_that_can_be_thrown_away_ends_within_its_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(history_program, "install_once", lambda *_args: None)
    monkeypatch.setattr(history_program, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    execs = _Execs(b"{}", 0, "runc")
    for within in (None, 60.0):
        history_program.run_history(
            execs,  # type: ignore[arg-type]
            _spec(),
            "restore",
            seconds=120,
            expected_container_id="c",
            within=within,
        )

    allowed = [(a["timeout_s"], json.loads(a["argv"][-1])["ends_after"]) for a in execs.asked]
    assert allowed == [(1020, 1015), (60, 55)]
    assert "within" not in json.loads(execs.asked[1]["argv"][-1])

    # The tries after the owners have opened their folders share that time.
    answers = [
        (1, {"error": "not_writable", "message": "x", "closed": {11001: ["a"]}}),
        (0, {}),
        (0, {"replaced": 1}),
    ]

    def slow(_spec: Any, argv: list[str], **kwargs: Any) -> Any:
        execs.asked.append(kwargs)
        clock[0] += 20
        returncode, said = answers.pop(0)
        return subprocess.CompletedProcess([], returncode, json.dumps(said).encode(), b"")

    execs.asked.clear()
    execs.backend.gid = 10001
    monkeypatch.setattr(execs, "exec_capture", slow)
    history_program.run_history(
        execs,  # type: ignore[arg-type]
        _spec(),
        "restore",
        seconds=120,
        expected_container_id="c",
        within=60.0,
    )
    assert [asked["timeout_s"] for asked in execs.asked] == [60, 40, 20]


@pytest.mark.parametrize(
    ("stdout", "returncode", "code"),
    [
        (b'{"error": "too_large", "message": "m"}', 1, "too_large"),
        (b"", 137, "failed"),
        (b"[]", 0, "failed"),
        (b"{}", 1, "failed"),
    ],
)
def test_a_program_that_fails_is_named_by_its_code(
    monkeypatch: pytest.MonkeyPatch, stdout: bytes, returncode: int, code: str
) -> None:
    with pytest.raises(HistoryError) as failed:
        _ask(monkeypatch, stdout, returncode)
    assert failed.value.code == code


class _Closed:
    """A manager whose restore needs folders that others have to open."""

    def __init__(self, *rounds: dict[int, list[str]], opens: bool = True) -> None:
        self.backend = SimpleNamespace(runtime="runc", gid=10001)
        self.commands = self
        self.rounds = list(rounds)
        self.opens = opens
        self.calls: list[tuple[Any, ...]] = []

    def exec_capture(self, _spec: Any, argv: list[str], **kwargs: Any) -> Any:
        request = json.loads(argv[-1])
        answer: dict[str, Any] = {"before": "p"}
        if request["command"] == "open":
            folders = json.loads(kwargs["input_bytes"])
            self.calls.append((kwargs["user_uid"], kwargs["user_gid"], *folders))
            if not self.opens:
                raise SandboxError("no answer")
        else:
            assert "user_uid" not in kwargs
            self.calls.append((request["command"],))
            if self.rounds:
                closed = self.rounds.pop(0)
                answer = {"error": "not_writable", "message": "m", "path": "a", "closed": closed}
        done = json.dumps(answer).encode()
        return subprocess.CompletedProcess([], int("error" in answer), done, b"")


def _restore(monkeypatch: pytest.MonkeyPatch, closed: _Closed) -> dict[str, Any]:
    monkeypatch.setattr(history_program, "install_once", lambda *_args: None)
    manager: Any = closed
    return history_program.run_history(
        manager, _spec(), "restore", seconds=5, expected_container_id="c", point="p"
    )


def test_the_owners_of_closed_folders_open_them_and_the_restore_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An answer has room for some of them; the next one names the others.
    closed = _Closed({11002: ["b"], 11001: ["a", "\udcff"]}, {11001: ["c"], 30000: ["d"]})
    assert _restore(monkeypatch, closed) == {"before": "p"}
    assert closed.calls == [
        ("restore",),
        (11001, 10001, "a", "\udcff"),
        (11002, 10001, "b"),
        ("restore",),
        (11001, 10001, "c"),
        (30000, 10001, "d"),
        ("restore",),
    ]


@pytest.mark.parametrize("stranger", [0, 1000, 10001, 11001 + 128])
def test_a_folder_of_root_or_a_stranger_keeps_every_folder_closed(
    monkeypatch: pytest.MonkeyPatch, stranger: int
) -> None:
    closed = _Closed({11001: ["a"], stranger: ["b"]})
    with pytest.raises(HistoryError) as refused:
        _restore(monkeypatch, closed)
    assert (refused.value.code, refused.value.path) == ("not_writable", "b")
    assert closed.calls == [("restore",)]


def test_a_folder_that_stays_closed_refuses_the_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = _Closed({11001: ["a"]}, {11001: ["a"]}, {11001: ["a"]})
    with pytest.raises(HistoryError, match="m") as refused:
        _restore(monkeypatch, closed)
    assert refused.value.code == "not_writable"
    assert closed.calls == [("restore",), (11001, 10001, "a"), ("restore",)]

    closed = _Closed({11001: ["a"]}, opens=False)
    with pytest.raises(HistoryError) as refused:
        _restore(monkeypatch, closed)
    assert refused.value.code == "not_opened", "another try may work"


def test_an_owner_reads_the_code_and_not_the_message() -> None:
    def refuse() -> dict[str, Any]:
        raise HistoryError("not_writable", "internal words", path="a/b", before="p")

    assert history_program.history_answer(refuse) == {
        "error": "not_writable",
        "path": "a/b",
        "before": "p",
    }

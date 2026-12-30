"""A Fork of a chat with an interrupted run is made only where the agent's history tells it apart.

The interrupted prompt has a number, though it may not have reached the history. Without the
count a Fork at an earlier message was cut one turn off. With the count alone, no message but the
newest could be forked for the rest of the chat.
"""

from __future__ import annotations

import itertools
import json
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from tests.support.pi_process import PiProcess
from tests.unit.test_live_sessions import _LiveProcess, _protocol_context, _turn_lines
from tests.unit.test_native_fork_helpers import _claude_script, _script

from cloud_agent.application.turns.session_fork import _numbers_to_count
from cloud_agent_host.driver_errors import ForkPointUnknown, place_in_history
from cloud_agent_host.runtimes import CodexRuntime, PiRuntime
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.interrupted_runs import NumberedTurns

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

_BRIDGE = _script("deploy/sandbox/http-agent-live-bridge")


def _bridge_place(turn_no: int, *, prompts: int, numbered: NumberedTurns) -> int | None:
    history = [
        {
            "info": {"id": f"user-{number}", "role": "user"},
            "parts": [{"type": "text", "text": "go"}],
        }
        for number in range(1, prompts + 1)
    ]
    latest, *interrupted = numbered
    try:
        payload = _BRIDGE["fork_payload"](history, turn_no, latest, tuple(interrupted))
    except _BRIDGE["ForkPointUnknown"]:
        return None
    # The servers are told the prompt after the turn, or nothing at the end of the history.
    return int(payload["messageID"].removeprefix("user-")) - 1 if payload else prompts


def _place(turn_no: int, *, prompts: int, numbered: NumberedTurns) -> int | None:
    try:
        return place_in_history(turn_no, prompts=prompts, numbered=numbered)
    except ForkPointUnknown:
        return None


@pytest.fixture(params=["host", "bridge", "claude"])
def place_of(request, monkeypatch):
    """Each of the three programs that have the rule."""
    if request.param != "claude":
        return {"host": _place, "bridge": _bridge_place}[request.param]
    helper = _claude_script(monkeypatch)["place_in_history"]
    return lambda turn_no, *, prompts, numbered: helper(turn_no, prompts, *numbered)


def _numbered(latest: int, interrupted: Iterable[int], turn_no: int) -> NumberedTurns:
    """As the control plane counts the interrupted turns of a chat that is forked at a turn."""
    after = sum(number > turn_no for number in interrupted)
    return NumberedTurns(latest, len(tuple(interrupted)) - after, after)


@pytest.mark.parametrize(
    ("turn_no", "prompts", "interrupted", "place"),
    [
        # Of five turns, one that lacks its prompt was interrupted.
        *((turn_no, 4, (2,), place) for turn_no, place in enumerate((1, 1, 2, 3, 4), start=1)),
        # All were saved, as those of an agent that writes a prompt at once.
        (3, 5, (2,), 3),
        # Two were interrupted, and one of them was saved: nothing tells which.
        *((turn_no, 4, (2, 4), place) for turn_no, place in enumerate((1, None, None, 3, 4), 1)),
        # Neither was.
        *((turn_no, 3, (2, 4), place) for turn_no, place in enumerate((1, 1, 2, 2, 3), start=1)),
        # The chat's first turn left nothing to fork at.
        (1, 4, (1,), None),
        # The history lacks a prompt for another reason, or holds one too many.
        (3, 4, (), None),
        (5, 4, (), 4),
        (4, 2, (2,), None),
        (3, 6, (2,), None),
        (5, 6, (2,), None),
        (5, 0, (1, 2, 3, 4, 5), None),
    ],
)
def test_a_turn_is_found_where_the_interrupted_ones_leave_no_doubt(
    place_of, turn_no, prompts, interrupted, place
):
    numbered = _numbered(5, interrupted, turn_no)
    assert place_of(turn_no, prompts=prompts, numbered=numbered) == place


def test_a_turn_is_never_found_in_the_wrong_place(place_of):
    """Every chat of up to six turns, with every choice of interrupted and of lost prompts.

    A refusal needs two histories of the same length in which the turn has another place.
    """
    for latest in range(1, 7):
        turns = range(1, latest + 1)
        for interrupted in _subsets(turns):
            for turn_no, missing in itertools.product(turns, range(len(interrupted) + 1)):
                places = {
                    turn_no - sum(number <= turn_no for number in lost)
                    for lost in itertools.combinations(interrupted, missing)
                }
                numbered = _numbered(latest, interrupted, turn_no)
                found = place_of(turn_no, prompts=latest - missing, numbered=numbered)
                certain = len(places) == 1 and places != {0}
                assert found == (places.pop() if certain else None), (turn_no, interrupted, missing)


def _subsets(turns: range) -> Iterator[tuple[int, ...]]:
    return itertools.chain.from_iterable(
        itertools.combinations(turns, size) for size in range(len(turns) + 1)
    )


@pytest.mark.parametrize(
    ("runtime", "interrupted", "numbered"),
    [
        ("codex", {}, None),
        ("codex", {"interrupted_run": True}, (3, 0, 0)),
        (
            "codex",
            {"interrupted_run": True, "interrupted_to": 1, "interrupted_after": 0},
            (3, 1, 0),
        ),
        (
            "claude-code",
            {"interrupted_run": True, "interrupted_to": 0, "interrupted_after": 2},
            (3, 0, 2),
        ),
        ("kilo", {}, (3, 0, 0)),
    ],
)
def test_an_ordinary_chats_history_is_taken_as_it_is(runtime, interrupted, numbered):
    operation = {"runtime_id": runtime, "latest_native_turn_no": 3, **interrupted}
    assert _numbers_to_count(operation) == numbered


#: The history holds two prompts of three. The turn that is forked, the interrupted turns up to it
#: and after it, and the turn of the history that the Fork ends at.
_TWO_OF_THREE = pytest.mark.parametrize(
    ("turn_no", "interrupted", "place"),
    [
        (3, (1, 0), 2),
        (2, (1, 0), 1),
        (1, (0, 1), 1),
        (2, (0, 1), 2),
        (2, (1, 1), None),
        (1, (0, 0), None),
    ],
)


@_TWO_OF_THREE
def test_codex_forks_a_thread_that_lacks_a_prompt(tmp_path, turn_no, interrupted, place):
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(context)
    session.ensure_started(model="gpt", reasoning_effort="high")
    turns = [{"id": "turn-1"}, {"id": "turn-2"}]
    process.feed = _turn_lines(
        {"id": "fork-read-op-3", "result": {"thread": {"id": "thread-a", "turns": turns}}},
        {"id": "fork-op-4", "result": {"thread": {"id": "child"}}},
    )

    def fork() -> str:
        return session.fork_native(
            source_session_id="thread-a",
            operation_id="op",
            source_native_turn_no=turn_no,
            numbered=NumberedTurns(3, *interrupted),
        )

    if place is None:
        with pytest.raises(ForkPointUnknown):
            fork()
    else:
        assert fork() == "child"
        assert f'"lastTurnId": "turn-{place}"' in process.sent[-1].replace('":"', '": "')


@_TWO_OF_THREE
def test_pi_forks_a_session_that_lacks_a_prompt(tmp_path, turn_no, interrupted, place):
    process = PiProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    process.state["sessionId"] = "pi-child"
    command = "clone" if place == 2 else "fork"
    answer = {"type": "response", "success": True}
    messages = [{"entryId": "user-1", "text": "one"}, {"entryId": "user-2", "text": "two"}]
    process.feed = _turn_lines(
        {
            **answer,
            "id": "fork-list-op-2",
            "command": "get_fork_messages",
            "data": {"messages": messages},
        },
        {**answer, "id": "fork-op-3", "command": command, "data": {"cancelled": False}},
    )

    def fork() -> str:
        return session.fork_native(
            source_session_id="pi-a",
            operation_id="op",
            source_native_turn_no=turn_no,
            numbered=NumberedTurns(3, *interrupted),
        )

    if place is None:
        with pytest.raises(ForkPointUnknown):
            fork()
    else:
        assert fork() == "pi-child"
        sent = json.loads(process.sent[-2])
        # The end of the session is copied. An earlier turn ends before the next one's prompt.
        assert (sent["type"], sent.get("entryId")) == (command, None if place == 2 else "user-2")


def _claude_entries() -> list[dict[str, Any]]:
    return [
        {
            "type": kind,
            "uuid": f"{kind}-{number}",
            "message": {"role": kind, "content": [{"type": "text", "text": "go"}]},
        }
        for number in (1, 2)
        for kind in ("user", "assistant")
    ]


@_TWO_OF_THREE
def test_claude_forks_a_transcript_that_lacks_a_prompt(
    monkeypatch, capsys, turn_no, interrupted, place
):
    script = _claude_script(monkeypatch)
    main = script["main"]
    made: list[Any] = []

    def fork(*args: Any, **kwargs: Any) -> Any:
        made.append((args, kwargs))
        return SimpleNamespace(session_id="child")

    monkeypatch.setitem(main.__globals__, "_session_entries", lambda *_a, **_k: _claude_entries())
    monkeypatch.setitem(main.__globals__, "fork_session", fork)
    told = map(str, (turn_no, 3, *interrupted))
    monkeypatch.setattr(sys, "argv", ["claude-session-fork", "source", *told])

    if place is None:
        with pytest.raises(SystemExit) as ended:
            main()
        assert ended.value.code == claude_member._FORK_POINT_UNKNOWN
        assert made == []
    else:
        main()
        assert f"assistant-{place}" in repr(made)


@pytest.mark.parametrize(
    ("count", "told"), [(None, ["2"]), (NumberedTurns(3, 1, 0), ["2", "3", "1", "0"])]
)
def test_the_claude_helper_is_told_the_count_only_when_there_is_one(monkeypatch, count, told):
    ran: list[list[str]] = []

    def run(_spec: Any, argv: list[str], **_kwargs: Any) -> Any:
        ran.append(argv)
        return SimpleNamespace(returncode=claude_member._FORK_POINT_UNKNOWN, stdout=b"", stderr=b"")

    manager = Mock()
    manager.exec_capture.side_effect = run
    launch = Mock(slot_id=0, thread_id="athr_source")
    with pytest.raises(ForkPointUnknown):
        claude_member.fork_session(manager, Mock(), "source", launch, 2, count)
    assert ran[-1][-len(told) - 2 :] == ["claude-session-fork", "source", *told]

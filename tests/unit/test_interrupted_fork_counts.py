"""A Fork of a chat with an interrupted run is made only where the agent's history tells it apart.

The interrupted prompt has a number, though it may not have reached the history. Without the
count a Fork at an earlier message was cut one turn off.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from tests.support.pi_process import PiProcess
from tests.unit.test_live_sessions import _LiveProcess, _protocol_context, _turn_lines
from tests.unit.test_native_fork_helpers import _claude_script

from cloud_agent.application.session_fork import _prompts_to_count
from cloud_agent_host.driver_errors import ForkPointUnknown, place_in_history
from cloud_agent_host.runtimes import CodexRuntime, PiRuntime
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_host.runtimes.live import driver_for


@pytest.mark.parametrize(
    ("turn_no", "prompts", "numbered", "place"),
    [(1, 3, 3, 1), (3, 3, 3, 3), (3, 2, 3, 2), (2, 2, 3, None), (1, 4, 3, None), (1, 0, 1, None)],
)
def test_only_the_end_of_a_history_with_another_count_is_found(turn_no, prompts, numbered, place):
    if place is not None:
        assert place_in_history(turn_no, prompts=prompts, numbered=numbered) == place
        return
    with pytest.raises(ForkPointUnknown):
        place_in_history(turn_no, prompts=prompts, numbered=numbered)


@pytest.mark.parametrize(
    ("runtime", "interrupted", "count"),
    [("codex", False, None), ("codex", True, 3), ("kilo", False, 3), ("opencode", True, 3)],
)
def test_an_ordinary_chats_history_is_taken_as_it_is(runtime, interrupted, count):
    operation = {
        "runtime_id": runtime,
        "interrupted_run": interrupted,
        "latest_native_turn_no": 3,
    }
    assert _prompts_to_count(operation) == count


#: The history holds two prompts of three: which turn is forked, and which one it ends at.
_TWO_OF_THREE = pytest.mark.parametrize(("turn_no", "place"), [(3, 2), (2, None), (1, None)])


@_TWO_OF_THREE
def test_codex_forks_only_at_the_end_of_a_thread_that_lacks_a_prompt(tmp_path, turn_no, place):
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
            latest_native_turn_no=3,
        )

    if place is None:
        with pytest.raises(ForkPointUnknown):
            fork()
    else:
        assert fork() == "child"
        assert f'"lastTurnId": "turn-{place}"' in process.sent[-1].replace('":"', '": "')


@_TWO_OF_THREE
def test_pi_forks_only_at_the_end_of_a_session_that_lacks_a_prompt(tmp_path, turn_no, place):
    process = PiProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    process.state["sessionId"] = "pi-child"
    answer = {"type": "response", "success": True}
    messages = [{"entryId": "user-1", "text": "one"}, {"entryId": "user-2", "text": "two"}]
    process.feed = _turn_lines(
        {
            **answer,
            "id": "fork-list-op-2",
            "command": "get_fork_messages",
            "data": {"messages": messages},
        },
        {**answer, "id": "fork-op-3", "command": "clone", "data": {"cancelled": False}},
    )

    def fork() -> str:
        return session.fork_native(
            source_session_id="pi-a",
            operation_id="op",
            source_native_turn_no=turn_no,
            latest_native_turn_no=3,
        )

    if place is None:
        with pytest.raises(ForkPointUnknown):
            fork()
    else:
        assert fork() == "pi-child"
        assert any('"clone"' in line for line in process.sent)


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
def test_claude_forks_only_at_the_end_of_a_transcript_that_lacks_a_prompt(
    monkeypatch, capsys, turn_no, place
):
    script = _claude_script(monkeypatch)
    main = script["main"]
    made: list[Any] = []

    def fork(*args: Any, **kwargs: Any) -> Any:
        made.append((args, kwargs))
        return SimpleNamespace(session_id="child")

    monkeypatch.setitem(main.__globals__, "_session_entries", lambda *_a, **_k: _claude_entries())
    monkeypatch.setitem(main.__globals__, "fork_session", fork)
    monkeypatch.setattr(sys, "argv", ["claude-session-fork", "source", str(turn_no), "3"])

    if place is None:
        with pytest.raises(SystemExit) as ended:
            main()
        assert ended.value.code == claude_member._FORK_POINT_UNKNOWN
        assert made == []
    else:
        main()
        assert f"assistant-{place}" in repr(made)


@pytest.mark.parametrize(("count", "told"), [(None, ["2"]), (3, ["2", "3"])])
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

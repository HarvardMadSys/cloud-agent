"""What the host keeps of a CLI's output in memory is bounded, and an honest turn fits."""

from __future__ import annotations

import json
import tracemalloc
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.runtime_lines import (
    SESSION_ID,
    closing_lines,
    opened_session,
    opened_turn,
)
from tests.unit.test_live_sessions import _live, _LiveProcess, _turn_lines
from tests.unit.test_live_stream_deltas import _codex_turn, _turn_completed

from cloud_agent_host import bounded_output
from cloud_agent_host.bounded_output import MAX_HELD_OUTPUT_BYTES, HeldOutput
from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.drivers import DriverError, TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.codex.app_server import CodexTurnUsage
from cloud_agent_host.runtimes.codex.open_reasoning import OpenReasoning
from cloud_agent_host.runtimes.live import driver_for, get_driver

if TYPE_CHECKING:
    from collections.abc import Callable

_MIB = 1024 * 1024
_PASSED = "passed the 1 MiB limit"


@pytest.fixture
def one_mib(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bound, small enough for a test to pass it."""
    monkeypatch.setattr(bounded_output, "MAX_HELD_OUTPUT_BYTES", _MIB)


def _codex_message(number: int, text: str) -> dict[str, Any]:
    item = {"type": "agentMessage", "id": f"m{number}", "text": text}
    return {"method": "item/completed", "params": {"threadId": "thread-a", "item": item}}


def _http_event(turn_id: str, kind: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "bridge": "event",
        "turn_id": turn_id,
        "event": {"type": kind, "properties": properties},
    }


def _http_turn(tmp_path: Any) -> tuple[_LiveProcess, Any, str]:
    process = _LiveProcess()
    context, _spawned = _live(process, tmp_path, "codex")
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = get_driver("opencode").launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="p", model="m"))
    return process, turn, json.loads(process.sent[-1])["id"]


def _text_part(turn_id: str, part_id: str, text: str) -> dict[str, Any]:
    part = {"id": part_id, "messageID": "a", "type": "text", "text": text}
    return _http_event(turn_id, "message.part.updated", {"part": part})


@pytest.mark.usefixtures("one_mib")
@pytest.mark.parametrize("line", [json.dumps({"noise": "x" * 1000}), "\n"])
def test_a_cli_that_talks_instead_of_answering_its_start_is_refused(tmp_path, line):
    """Empty lines too: each one kept costs more than the byte it holds."""
    process = _LiveProcess()
    context, _spawned = _live(process, tmp_path, "codex")
    process.feed = [line] * 20_000
    session = get_driver("codex").launch_live(context)
    with pytest.raises(DriverError, match=f"output before its turn {_PASSED}"):
        session.ensure_started(model="m", reasoning_effort=None)
    assert process.feed


@pytest.mark.usefixtures("one_mib")
def test_prefetched_lines_stop_counting_once_a_turn_reads_them(tmp_path):
    process, turn = _codex_turn(tmp_path)
    session = turn._session
    noise = json.dumps({"method": "noise", "params": {"text": "x" * 1000}})
    for number in range(4):
        process.feed = [*[noise] * 700, json.dumps({"id": "wanted"})]
        session._read_until(lambda value: value.get("id") == "wanted")
        process.feed = _turn_lines(_codex_message(number, "ok"), _turn_completed())
        assert sum(line == noise for line in turn.raw_lines()) == 700


@pytest.mark.usefixtures("one_mib")
def test_a_codex_turns_messages_are_bounded(tmp_path):
    process, turn = _codex_turn(tmp_path)
    messages = (_codex_message(number, "x" * 1000) for number in range(2000))
    process.feed = _turn_lines(*messages, _turn_completed())
    with pytest.raises(DriverError, match=f"answer {_PASSED}"):
        turn.wait()


def _thinking(item_id: str) -> list[dict[str, Any]]:
    """An item of a translated answer that takes 100 kB."""
    where = {"threadId": "thread-a", "turnId": "turn-a"}
    item = {"type": "reasoning", "id": item_id}
    delta = {**where, "itemId": item_id, "summaryIndex": 0, "delta": "x" * 10_000}
    return [
        {"method": "item/started", "params": {**where, "item": item}},
        *[{"method": "item/reasoning/summaryTextDelta", "params": delta}] * 10,
    ]


@pytest.mark.usefixtures("one_mib")
def test_translated_thinking_is_bounded_while_it_is_open():
    reasoning = OpenReasoning()
    for number in range(50):
        for line in _thinking(f"r{number}"):
            reasoning.ended_before(line, own_thread=None)
    with pytest.raises(DriverError, match=f"unfinished thinking {_PASSED}"):
        for line in [*_thinking("r"), *_thinking("r")[1:] * 20]:
            reasoning.ended_before(line, own_thread=None)


@pytest.mark.usefixtures("one_mib")
def test_a_claude_turns_messages_are_bounded(tmp_path):
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    message = {"content": [{"type": "text", "text": "x" * 1000}], "usage": {}}
    process.feed = _turn_lines(*({"type": "assistant", "message": message} for _ in range(2000)))
    turn = session.start_turn(TurnInput(prompt="p", model="m"))
    with pytest.raises(DriverError, match=f"answer {_PASSED}"):
        list(turn.iter_events())


def _claude_request(number: int, tool_name: str, **tool_input: Any) -> str:
    request = {"subtype": "can_use_tool", "tool_name": tool_name, "input": tool_input}
    return json.dumps({"type": "control_request", "request_id": f"r{number}", "request": request})


_CHOICE = {"question": "Which?", "header": "", "options": [{"label": "A"}]}


@pytest.mark.usefixtures("one_mib")
@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("AskUserQuestion", {"questions": [_CHOICE], "note": "x" * 100_000}),
        ("ExitPlanMode", {"plan": "x" * 100_000}),
    ],
)
def test_a_claude_turns_questions_are_bounded_with_what_the_answer_returns(
    tmp_path, tool_name, tool_input
):
    _process, turn = opened_turn("claude-code", str(tmp_path))
    with pytest.raises(DriverError, match=f"questions {_PASSED}"):
        for number in range(20):
            turn.events_for_line(_claude_request(number, tool_name, **tool_input))
    assert len(turn.pending_questions()) in (9, 10)


def test_what_a_claude_question_keeps_takes_no_more_memory_than_is_counted(tmp_path):
    """Kept as decoded objects, such an input takes many times its text."""
    _process, turn = opened_turn("claude-code", str(tmp_path))
    line = _claude_request(0, "AskUserQuestion", questions=[_CHOICE], note=[{"a": []}] * 20_000)
    tracemalloc.start()
    try:
        turn.events_for_line(line)
        # The turn remembers the last line it read.
        turn.events_for_line(json.dumps({"type": "noise"}))
        kept, _peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(turn.pending_questions()) == 1
    assert kept < 2 * len(line)


def _codex_note(method: str, **params: Any) -> dict[str, Any]:
    return {"method": method, "params": {"threadId": SESSION_ID, "turnId": "turn-a", **params}}


def _codex_spawn(call_id: str, thread_id: str) -> dict[str, Any]:
    item = {"type": "collabAgentToolCall", "tool": "spawnAgent", "id": call_id}
    return _codex_note("item/completed", item={**item, "receiverThreadIds": [thread_id]})


def _codex_usage(thread_id: str, turn_id: str, count: Any) -> dict[str, Any]:
    usage = {"last": {"inputTokens": 1}, "total": {"inputTokens": count}}
    note = "thread/tokenUsage/updated"
    return _codex_note(note, threadId=thread_id, turnId=turn_id, tokenUsage=usage)


def _bridge_tool(call_id: str, **state: Any) -> dict[str, Any]:
    part = {"type": "tool", "id": "p", "callID": call_id, "tool": "bash", "state": state}
    return _http_event("turn-1", "message.part.updated", {"part": part})


def _bridge_delta(event_id: str, part_id: str) -> dict[str, Any]:
    delta = {"partID": part_id, "field": "text", "delta": "x"}
    line = _http_event("turn-1", "message.part.delta", delta)
    return {**line, "event": {"id": event_id, **line["event"]}}


def _acp_tool(kind: str, call_id: str, **update: Any) -> dict[str, Any]:
    update = {"sessionUpdate": kind, "toolCallId": call_id, **update}
    return {"method": "session/update", "params": {"sessionId": SESSION_ID, "update": update}}


def _claude_call(call_id: str, agent: str | None = None, name: str = "Bash") -> dict[str, Any]:
    call = {"type": "tool_use", "id": call_id, "name": name, "input": {}}
    return {"type": "assistant", "parent_tool_use_id": agent, "message": {"content": [call]}}


def _claude_system(subtype: str, **fields: Any) -> dict[str, Any]:
    return {"type": "system", "subtype": subtype, **fields}


def _claude_notice(task_id: str) -> dict[str, Any]:
    content = f"<task-notification>\n<task-id>{task_id}</task-id>"
    origin = {"kind": "task-notification"}
    return {"type": "user", "isReplay": True, "origin": origin, "message": {"content": content}}


def _claude_refusal(agent: str, status: int = 401) -> dict[str, Any]:
    retry = {"agent_id": agent, "attempt": 1, "error_status": status}
    return {"type": "system", "subtype": "task_progress", "subagent_retry": retry}


def _grok_note(happened: str, agent: str, **fields: Any) -> dict[str, Any]:
    update = {"sessionUpdate": f"subagent_{happened}", "subagent_id": agent, **fields}
    params = {"sessionId": SESSION_ID, "update": update}
    return {"method": "_x.ai/session_notification", "params": params}


def _pi_update(kind: str, **update: Any) -> dict[str, Any]:
    return {"type": "message_update", "assistantMessageEvent": {"type": kind, **update}}


#: The texts that a CLI chooses and the host keeps for a turn or longer: the CLI, what a refusal
#: names, how often one text is kept, and the lines that bring it.
_KEPT: dict[str, tuple[str, str, int, Callable[[str], list[dict[str, Any]]]]] = {
    "codex-call": (
        "codex",
        "tool calls",
        1,
        lambda text: [_codex_note("item/started", item={"type": "mcpToolCall", "id": text})],
    ),
    "codex-streamed-item": (
        "codex",
        "tool calls",
        2,
        lambda text: [_codex_note("item/reasoning/textDelta", itemId=text, delta="x")],
    ),
    "codex-streamed-part": (
        "codex",
        "tool calls",
        1,
        lambda text: [_codex_note("item/reasoning/textDelta", itemId="i", part=text, delta="x")],
    ),
    "codex-subagent": ("codex", "subagents", 2, lambda text: [_codex_spawn("c", text)]),
    "codex-spawning-call": ("codex", "subagents", 1, lambda text: [_codex_spawn(text, text[:9])]),
    "codex-usage-thread": ("codex", "subagents", 1, lambda text: [_codex_usage(text, "t", 1)]),
    "codex-usage-turn": ("codex", "subagents", 1, lambda text: [_codex_usage(text[:9], text, 1)]),
    "codex-usage-total": (
        "codex",
        "subagents",
        1,
        lambda text: [_codex_usage(text[:9], "t", text)],
    ),
    "opencode-call": (
        "opencode",
        "tool calls",
        1,
        lambda text: [_bridge_tool(text, status="running")],
    ),
    "opencode-pruned-call": (
        "opencode",
        "tool calls",
        1,
        lambda text: [_bridge_tool(text, status="completed", time={"compacted": 3})],
    ),
    "acp-finished-call": (
        "grok",
        "tool calls",
        2,
        lambda text: [
            _acp_tool("tool_call", text, title="Run"),
            _acp_tool("tool_call_update", text, status="completed"),
        ],
    ),
    "claude-call": ("claude-code", "tool calls", 1, lambda text: [_claude_call(text)]),
    "claude-subagents-call": (
        "claude-code",
        "tool calls",
        2,
        lambda text: [_claude_call(text, "a")],
    ),
    "claude-subagent": ("claude-code", "tool calls", 1, lambda text: [_claude_call("c", text)]),
    "claude-monitor": (
        "claude-code",
        "background tasks",
        1,
        lambda text: [_claude_call(text, name="Monitor")],
    ),
    "claude-started-task": (
        "claude-code",
        "background tasks",
        2,
        lambda text: [_claude_system("task_started", task_id=text, tool_use_id=text)],
    ),
    "claude-listed-task": (
        "claude-code",
        "background tasks",
        1,
        lambda text: [_claude_system("background_tasks_changed", tasks=[{"task_id": text}])],
    ),
    "claude-read-notice": (
        "claude-code",
        "background tasks",
        1,
        lambda text: [_claude_notice(text)],
    ),
    "claude-refused-agent": ("claude-code", "tool calls", 1, lambda text: [_claude_refusal(text)]),
    "grok-subagent": ("grok", "subagents", 1, lambda text: [_grok_note("spawned", text)]),
    "grok-result-to-take": (
        "grok",
        "subagents",
        1,
        lambda text: [_grok_note("spawned", text), _grok_note("finished", text, will_wake=True)],
    ),
    "claude-new-kind": ("claude-code", "unknown records", 1, lambda text: [{"type": text}]),
    "pi-block": (
        "pi",
        "unfinished message",
        1,
        lambda text: [_pi_update("text_end", contentIndex=0, content=text)],
    ),
    "pi-new-kind": ("pi", "unknown records", 1, lambda text: [_pi_update(text)]),
}


@pytest.mark.usefixtures("one_mib")
@pytest.mark.parametrize("kept", _KEPT)
def test_each_text_kept_of_a_cli_is_counted(tmp_path, kept):
    runtime, what, copies, lines = _KEPT[kept]
    process, turn = opened_turn(runtime, str(tmp_path))
    texts = [f"{number:08}-{'x' * 10_000}" for number in range(120)]
    process.feed = _turn_lines(*(line for text in texts for line in lines(text)))
    with pytest.raises(DriverError, match=f"{what} {_PASSED}"):
        list(turn.iter_events())
    taken = len(texts) - len(process.feed) // len(lines(""))
    assert taken <= _MIB // (copies * 10_000) + 1


@pytest.mark.usefixtures("one_mib")
def test_the_turn_id_kept_of_a_codex_subagent_is_counted():
    usage = CodexTurnUsage(HeldOutput("subagents"))
    with pytest.raises(DriverError, match=f"subagents {_PASSED}"):
        for number in range(120):
            usage.spawned(f"thread-{number}", "x" * 10_000)


def test_the_ids_of_refused_questions_are_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(bounded_output, "MAX_HELD_OUTPUT_BYTES", 100_000)
    process, turn = opened_turn("opencode", str(tmp_path))
    question = {"id": "q", "sessionID": SESSION_ID, "questions": []}
    process.feed = _turn_lines(*[_http_event("turn-1", "question.asked", question)] * 2000)
    with pytest.raises(DriverError, match="tool calls passed"):
        list(turn.iter_events())


@pytest.mark.usefixtures("one_mib")
def test_what_claude_says_of_tasks_in_a_turn_of_its_own_is_counted(tmp_path):
    process, session = opened_session("claude-code", str(tmp_path))
    ended = _claude_system("task_notification", task_id="b", status="completed", text="x" * 10_000)
    process.feed = _turn_lines(*[ended] * 120)
    with pytest.raises(DriverError, match=f"output before its turn {_PASSED}"):
        session.stop_own_turn(json.dumps(_claude_system("init")))


_ID = "i" * 10_000


@pytest.mark.usefixtures("one_mib")
@pytest.mark.parametrize(
    ("runtime", "lines"),
    [
        ("codex", lambda number: [_codex_note("item/reasoning/textDelta", itemId=_ID, delta="x")]),
        ("codex", lambda number: [_codex_spawn("c", _ID)]),
        ("codex", lambda number: [_codex_usage(_ID, "turn-a", number)]),
        ("opencode", lambda number: [_bridge_delta(f"evt_{number}", _ID)]),
        (
            "claude-code",
            lambda number: [_claude_system("background_tasks_changed", tasks=[{"task_id": _ID}])],
        ),
        (
            "claude-code",
            lambda number: [_claude_system("task_started", task_id=_ID, tool_use_id=_ID)],
        ),
        ("claude-code", lambda number: [_claude_call(_ID, agent=_ID)]),
        (
            "claude-code",
            lambda number: [_claude_refusal(_ID), _claude_refusal(_ID, status=529)],
        ),
        (
            "grok",
            lambda number: [
                _grok_note("spawned", _ID),
                _grok_note("finished", _ID, will_wake=True),
                {
                    "method": "_x.ai/session_notification",
                    "params": {
                        "sessionId": SESSION_ID,
                        "update": {
                            "sessionUpdate": "turn_completed",
                            "prompt_id": f"subagent-completed-{_ID}",
                        },
                    },
                },
            ],
        ),
        (
            "pi",
            lambda number: [
                _pi_update("thinking_end", contentIndex=0, content=_ID),
                {"type": "message_end", "message": {"role": "assistant"}},
            ],
        ),
    ],
    ids=[
        "stream",
        "subagent",
        "usage",
        "http-stream",
        "tasks",
        "started-task",
        "subagent-call",
        "refused-agent",
        "grok-subagent",
        "messages",
    ],
)
def test_what_a_cli_repeats_is_counted_once(tmp_path, runtime, lines):
    process, turn = opened_turn(runtime, str(tmp_path))
    repeated = [line for number in range(120) for line in lines(number)]
    process.feed = _turn_lines(*repeated, *closing_lines(runtime))
    assert turn.wait().status == "completed"


def _listed_turns(process: Any, session: Any, count: int, **turn: Any) -> None:
    """Have Codex list ``count`` turns, one for each page."""
    first = session._request_sequence + 1
    process.feed = _turn_lines(
        *(
            {
                "id": f"fork-list-fork-{first + number}",
                "result": {
                    "data": [{"id": f"t{number}", "items": [{"type": "userMessage"}], **turn}],
                    "nextCursor": f"{number}" if number < count - 1 else None,
                },
            }
            for number in range(count)
        )
    )


@pytest.mark.usefixtures("one_mib")
def test_the_turns_listed_for_a_fork_are_counted(tmp_path):
    process, session = opened_session("codex", str(tmp_path))
    _listed_turns(process, session, 120, items=[{"type": "x" * 10_000}])
    with pytest.raises(DriverError, match=f"list of turns {_PASSED}"):
        session._list_turns(SESSION_ID, "fork", 1000)


@pytest.mark.usefixtures("one_mib")
def test_the_errors_of_the_turns_listed_for_a_fork_are_not_kept(tmp_path):
    process, session = opened_session("codex", str(tmp_path))
    error = {"message": "x" * 10_000, "codexErrorInfo": "contextWindowExceeded"}
    _listed_turns(process, session, 120, error=error)
    turns = session._list_turns(SESSION_ID, "fork", 1000)
    assert len(turns) == 120
    assert turns[0]["error"] == {"codexErrorInfo": "contextWindowExceeded"}


@pytest.mark.usefixtures("one_mib")
@pytest.mark.parametrize("filled", ["parts", "deltas", "roles"])
def test_an_http_turns_accumulators_are_bounded(tmp_path, filled):
    process, turn, turn_id = _http_turn(tmp_path)

    def lines(number: int) -> dict[str, Any]:
        if filled == "parts":
            return _text_part(turn_id, f"p{number}", "x" * 1000)
        if filled == "roles":
            info = {"id": f"m{number}" + "x" * 1000, "role": "user"}
            return _http_event(turn_id, "message.updated", {"info": info})
        delta = {"partID": "p", "messageID": "a", "field": "text", "delta": "x" * 1000}
        return _http_event(turn_id, "message.part.delta", delta)

    process.feed = _turn_lines(_text_part(turn_id, "p", ""), *(lines(n) for n in range(2000)))
    with pytest.raises(DriverError, match=f"answer {_PASSED}"):
        list(turn.iter_events())


@pytest.mark.usefixtures("one_mib")
def test_an_http_part_sent_again_is_counted_once(tmp_path):
    process, turn, turn_id = _http_turn(tmp_path)
    text = "x" * 100_000
    process.feed = _turn_lines(
        _http_event(turn_id, "message.updated", {"info": {"id": "a", "role": "assistant"}}),
        *(_text_part(turn_id, "p", text) for _ in range(50)),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    assert turn.wait().final_output == text


def _acp_update(session_id: str, kind: str, text: str) -> dict[str, Any]:
    update = {"sessionUpdate": kind, "content": {"type": "text", "text": text}}
    return {"method": "session/update", "params": {"sessionId": session_id, "update": update}}


@pytest.mark.usefixtures("one_mib")
def test_an_acp_answers_block_is_bounded(tmp_path):
    process, turn = opened_turn("grok", str(tmp_path))
    session_id = turn._session.runtime.session_id
    chunk = _acp_update(session_id, "agent_message_chunk", "x" * 1000)
    process.feed = _turn_lines(*[chunk] * 2000)
    with pytest.raises(DriverError, match=_PASSED):
        list(turn.iter_events())


@pytest.mark.usefixtures("one_mib")
def test_a_preview_counts_only_the_answers_still_being_written():
    preview = ReplyPreview(lambda: 0.0)
    for number in range(20):
        preview.add(f"p{number}", "x" * 100_000)
        preview.grow_to(f"p{number}", "y" * 100_000)
        preview.finish(f"p{number}")
    with pytest.raises(DriverError, match=f"unfinished answer {_PASSED}"):
        for number in range(20):
            preview.add(f"q{number}", "x" * 100_000)


def test_bytes_are_counted_and_the_bound_itself_is_allowed():
    held = HeldOutput("answer")
    held.change(added="é" * (MAX_HELD_OUTPUT_BYTES // 2))
    with pytest.raises(DriverError, match="the agent's answer passed the 32 MiB limit"):
        held.change(added="x")


def test_an_honest_large_turn_completes(tmp_path):
    process, turn = _codex_turn(tmp_path)
    process.feed = _turn_lines(
        *(_codex_message(number, "x" * _MIB) for number in range(16)), _turn_completed()
    )
    result = turn.wait()
    assert result.status == "completed"
    assert len(result.final_output) > 16 * _MIB

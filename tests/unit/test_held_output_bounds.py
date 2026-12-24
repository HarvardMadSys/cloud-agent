"""What the host keeps of a CLI's output in memory is bounded, and an honest turn fits."""

from __future__ import annotations

import json
import tracemalloc
from typing import Any

import pytest
from tests.support.runtime_lines import opened_turn
from tests.unit.test_live_sessions import _live, _LiveProcess, _turn_lines
from tests.unit.test_live_stream_deltas import _codex_turn, _turn_completed

from cloud_agent_host import bounded_output
from cloud_agent_host.bounded_output import MAX_HELD_OUTPUT_BYTES, HeldOutput
from cloud_agent_host.drivers import DriverError, TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime, ReplyPreview
from cloud_agent_host.runtimes.codex.open_reasoning import OpenReasoning
from cloud_agent_host.runtimes.live import driver_for, get_driver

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

"""A CLI line nested deeper than Python's recursion limit no longer fails the turn.

A tool's input is the model's to shape, so it can nest past the 1,000 frames a
recursive walk gets, and past the levels ``json.loads`` reads at all (about
10,000). The first failed the turn in the sandbox manager, as the second failed
it where the line was parsed. Now a line nested no deeper than
``MAX_CLI_LINE_DEPTH`` is read whole, and in a deeper one each object or array
past the bound becomes a notice, so its record is read like any other: an event
is an event, and a line that ends the turn still ends it. The bound is half
what ``json.loads`` reads, so the frame that carries a line's event on to the
runner, a little deeper than the line, is encoded and parsed again on any
stack. An integer too long for ``int`` becomes a notice the same way.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from tests.unit.test_acp_session import (
    _MODEL,
    _AcpProcess,
    _answer,
    _opened,
    _session,
    _shown,
    _update,
)
from tests.unit.test_claude_turn_settlement import (
    _INIT,
    _RESULT,
    _Background,
    _read,
    _say,
    _turn,
    resident as resident,
)
from tests.unit.test_live_sessions import _live, _LiveProcess, _turn_lines
from tests.unit.test_native_questions import _plan_turn, _turn as _question_turn

from cloud_agent_host.drivers import TURN_COMPLETED, TURN_STARTED, JsonResidentSession, TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime, CodexRuntime, get_runtime
from cloud_agent_host.runtimes.events import LIFECYCLE, MESSAGE, TOOL_RESULT, TOOL_USE
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.event_payloads import (
    DEPTH_NOTICE,
    INTEGER_NOTICE,
    MAX_CLI_LINE_DEPTH,
    parsed_cli_line,
)

#: Far past the 1,000 frames Python allows, and within the depth a line may nest.
_DEEP = 3000
#: Past the bound though ``json.loads`` reads it, and past what ``json.loads``
#: reads at all, where it raises RecursionError, not a decode error.
_TOO_DEEP_LEVELS = [MAX_CLI_LINE_DEPTH + 1, 12_000]
#: A line a hundred levels past the bound, for the lines that end a turn.
_PAST_THE_BOUND = MAX_CLI_LINE_DEPTH + 100
#: More digits than ``int`` reads from text.
_LONG_INTEGER = "9" * 5000


def _nested(levels: int, leaf: Any = "leaf") -> Any:
    value: Any = leaf
    for _ in range(levels):
        value = [value]
    return value


def _lists_around_the_notice(value: Any) -> int | None:
    """How many arrays, one in another, ``value`` nests around ``DEPTH_NOTICE``; else None."""
    lists = 0
    while isinstance(value, list) and len(value) == 1:
        value, lists = value[0], lists + 1
    return lists if value == DEPTH_NOTICE else None


def _with_deep(record: dict[str, Any], lists: int) -> str:
    """``record``'s line with ``lists`` arrays, one in another, under its ``deep`` key."""
    return json.dumps(record).replace('"deep": null', '"deep": ' + "[" * lists + "]" * lists)


def _tool_use_line(input_json: str) -> str:
    """A Claude tool call whose input is ``input_json``, which ``json`` need not write."""
    head = json.dumps(
        {
            "type": "assistant",
            "message": {
                "id": "msg_1",
                "content": [{"type": "tool_use", "id": "toolu_1", "name": "X", "input": None}],
            },
        }
    )
    return head.replace('"input": null', f'"input": {{"q": {input_json}}}')


def _line_nested(levels: int) -> str:
    """A Claude tool call nested ``levels`` deep in all, the line being the first level."""
    # The line, its message, the content list, the tool call and its input.
    lists = levels - 5
    return _tool_use_line("[" * lists + "]" * lists)


def _read_past_the_bound() -> dict[str, Any]:
    """What :func:`_line_nested` is read as past the bound: arrays down to it, then the notice."""
    kept = MAX_CLI_LINE_DEPTH - 5
    return json.loads(_tool_use_line(json.dumps(_nested(kept, DEPTH_NOTICE))))


def _run_turn(resident, *lines: str, result: str = json.dumps(_RESULT)) -> list[Any]:
    """The events of one resident Claude turn whose stream carries ``lines``, then ``result``."""
    process = resident.process
    process.emit(_INIT, _read("go"))
    for line in lines:
        process._stdout.put(line)
    process.emit(_say("done"))
    process._stdout.put(result)
    turn = _turn(resident, "go")
    return _Background(lambda: list(turn.iter_events())).result(
        "the turn's event stream did not reach its boundary"
    )


def test_a_turn_whose_tool_input_nests_past_the_recursion_limit_completes(resident):
    events = _run_turn(resident, _tool_use_line(json.dumps(_nested(_DEEP))))

    (tool_use,) = [event for event in events if event.event_type == "tool_use"]
    value = tool_use.payload["input"]["q"]
    for _ in range(_DEEP):
        value = value[0]
    assert value == "leaf"
    assert events[-1].event_type == TURN_COMPLETED
    assert events[-1].payload["final_output"] == "done"


@pytest.mark.parametrize("levels", _TOO_DEEP_LEVELS)
def test_a_turn_with_a_line_nested_past_the_bound_reports_its_event_and_completes(resident, levels):
    events = _run_turn(resident, _line_nested(levels))

    (tool_use,) = [event for event in events if event.event_type == "tool_use"]
    assert tool_use.payload["id"] == "toolu_1"
    # The line, its message, the content list, the tool call and its input
    # come first: the arrays under ``q`` are kept down to the bound.
    assert _lists_around_the_notice(tool_use.payload["input"]["q"]) == MAX_CLI_LINE_DEPTH - 5
    assert events[-1].event_type == TURN_COMPLETED
    assert events[-1].payload["final_output"] == "done"


@pytest.mark.parametrize("levels", _TOO_DEEP_LEVELS)
def test_every_parser_of_a_cli_line_reads_the_record_of_one_nested_past_the_bound(levels):
    line = _line_nested(levels)
    claude = ClaudeCodeRuntime()

    assert parsed_cli_line(line) == _read_past_the_bound()
    event = claude.parse_event(line)
    assert event.event_type == "tool_use"
    assert event.payload["input"] == _read_past_the_bound()["message"]["content"][0]["input"]
    assert claude.turn_settled(line) is False
    # Codex, OpenCode, Kilo, Grok Build and Muse Code read their lines with the
    # shared session's parser.
    assert JsonResidentSession._object(line) == _read_past_the_bound()
    # pi reads the record's type, which it does not know.
    assert [event.payload["reason"] for event in get_runtime("pi").parse_events(line)] == [
        "unknown type 'assistant'"
    ]


def test_a_line_nested_as_deep_as_the_bound_is_read_whole():
    line = _line_nested(MAX_CLI_LINE_DEPTH)

    assert parsed_cli_line(line) == json.loads(line)
    assert ClaudeCodeRuntime().parse_event(line).event_type == "tool_use"
    assert JsonResidentSession._object(line) == json.loads(line)


def test_only_nesting_counts_against_the_bound():
    # More brackets than the bound, in a string or side by side, nest no deeper.
    in_text = json.dumps({"text": "[" * (MAX_CLI_LINE_DEPTH + 1)})
    side_by_side = json.dumps([[]] * (MAX_CLI_LINE_DEPTH + 1))
    # Past the bound, brackets in a string are passed over with it.
    deep_with_text = _tool_use_line(
        "[" * (MAX_CLI_LINE_DEPTH - 4) + json.dumps('"]} [{') + "]" * (MAX_CLI_LINE_DEPTH - 4)
    )

    assert parsed_cli_line(in_text) == json.loads(in_text)
    assert parsed_cli_line(side_by_side) == json.loads(side_by_side)
    assert parsed_cli_line(deep_with_text) == _read_past_the_bound()


@pytest.mark.parametrize(
    "line",
    ["{", "[" * 10_001, "[" * 12_000, _tool_use_line("[" * 12_000)],
    ids=[
        "unclosed",
        "unclosed-short-past-what-json-reads",
        "unclosed-past-what-json-reads",
        "cut-off-past-the-bound",
    ],
)
def test_a_line_that_is_not_json_still_raises_a_decode_error(line):
    with pytest.raises(json.JSONDecodeError):
        parsed_cli_line(line)


@pytest.mark.parametrize(
    "head",
    ["[" * 12_000 + '"', "[" + "1" * 5_000 + ', "'],
    ids=["nested-past-what-json-reads", "integer-too-long"],
)
def test_a_malformed_long_line_is_refused_in_linear_time(head):
    line = head + "a" * 1_000_000
    started = time.perf_counter()

    with pytest.raises(json.JSONDecodeError):
        parsed_cli_line(line)

    # Linear time is about ten milliseconds.
    assert time.perf_counter() - started < 2


def test_a_long_line_read_again_is_read_alike_and_as_a_new_value():
    line = _line_nested(12_000)

    first, second = parsed_cli_line(line), parsed_cli_line(line)

    assert first == second == _read_past_the_bound()
    assert first is not second


@pytest.mark.parametrize("pad", [0, 20_000], ids=["short-line", "long-line"])
def test_an_integer_too_long_for_int_is_read_as_a_notice(pad):
    record = {"type": "result", "subtype": "success", "n": None, "pad": "x" * pad, "m": 7}
    line = json.dumps(record).replace('"n": null', f'"n": -{_LONG_INTEGER}')

    assert parsed_cli_line(line) == {**record, "n": INTEGER_NOTICE}
    assert ClaudeCodeRuntime().turn_settled(line) is True
    assert JsonResidentSession._object(line) == {**record, "n": INTEGER_NOTICE}


def test_a_turn_whose_result_nests_past_the_bound_completes(resident):
    # The line and the result's ``deep`` arrays.
    result = _with_deep({**_RESULT, "deep": None}, _PAST_THE_BOUND - 1)

    events = _run_turn(resident, result=result)

    assert events[-1].event_type == TURN_COMPLETED
    assert events[-1].payload["final_output"] == "done"


def test_a_codex_turn_whose_completion_nests_past_the_bound_completes(tmp_path):
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    process.feed = _turn_lines({"id": "turn-3", "result": {"turn": {"id": "turn-a"}}})
    turn = session.start_turn(TurnInput(prompt="go", model="m"))
    said = {
        "method": "item/completed",
        "params": {"item": {"type": "agentMessage", "id": "i", "text": "done"}},
    }
    completed = {
        "method": "turn/completed",
        "params": {"turn": {"id": "turn-a", "status": "completed", "deep": None}},
    }
    # The line, its params and the turn hold the ``deep`` arrays.
    process.feed += [json.dumps(said), _with_deep(completed, _PAST_THE_BOUND - 3)]

    result = _Background(turn.wait).result("the Codex turn did not complete")

    assert result.final_output == "done"


def test_pi_ends_a_run_whose_end_nests_past_the_bound():
    end = {"type": "agent_end", "messages": [{"role": "assistant", "deep": None}]}
    # The line, its messages and the message hold the ``deep`` arrays.
    line = _with_deep(end, _PAST_THE_BOUND - 3)

    events = get_runtime("pi").parse_events(line)

    assert [(event.event_type, event.payload) for event in events] == [
        (LIFECYCLE, {"phase": "result"})
    ]


def test_a_question_whose_input_nests_past_the_recursion_limit_is_asked_and_answered(tmp_path):
    process, _session, turn, request, response, _spawned = _question_turn(tmp_path, "claude")
    turn.events_for_line(
        json.dumps({"type": "control_cancel_request", "request_id": request["request_id"]})
    )
    request["request_id"] = "deep-question-1"
    request["request"]["input"]["context"] = _nested(_DEEP)

    turn.events_for_line(json.dumps(request))
    (pending,) = turn.pending_questions()
    question_id = pending["questions"][0]["id"]
    assert turn.answer_question(pending["request_id"], {question_id: ["B"]}).accepted

    reply = json.loads(process.sent[-1])
    assert reply["response"]["request_id"] == "deep-question-1"
    assert reply["response"]["response"] == {
        **response["response"]["response"],
        "updatedInput": {
            **response["response"]["response"]["updatedInput"],
            "context": _nested(_DEEP),
        },
    }


def test_a_plan_whose_input_nests_past_the_recursion_limit_is_approved(tmp_path):
    original = {"plan": "# Plan\n\n1. Fix it.", "context": _nested(_DEEP)}
    process, _session, turn, _request = _plan_turn(tmp_path, original)

    (pending,) = turn.pending_questions()
    assert turn.answer_question(pending["request_id"], {"0": ["Approve plan"]}).accepted

    reply = json.loads(process.sent[-1])
    assert reply["response"]["request_id"] == "plan-native-1"
    assert reply["response"]["response"] == {"behavior": "allow", "updatedInput": original}


def test_the_frame_of_the_deepest_line_read_is_encoded_and_read_again():
    # Codex's raw row carries a whole notification, in a frame two levels
    # deeper than its line: the bound leaves both encoders room for it.
    notification = parsed_cli_line(_line_nested(MAX_CLI_LINE_DEPTH))
    frame = json.dumps({"kind": "event", "payload": {"notification": notification}})

    assert json.loads(frame)["payload"]["notification"] == notification


def _acp_tool_call(raw_input_json: str) -> str:
    """An ACP tool call whose ``rawInput`` is ``raw_input_json``, three levels down."""
    line = json.dumps(_update("tool_call", toolCallId="t1", title="Run", rawInput=None))
    return line.replace('"rawInput": null', f'"rawInput": {raw_input_json}')


def _acp_turn(tmp_path, line: str) -> list[Any]:
    """The events of one Grok Build turn whose stream carries ``line``.

    Muse Code runs the same ACP session, so this is its path as well.
    """
    process = _AcpProcess(*_opened())
    process.feed += [line, json.dumps(_answer("prompt-3", {"stopReason": "end_turn"}))]
    session, _ = _session(process, tmp_path)
    return list(session.start_turn(TurnInput(prompt="go", model=_MODEL)).iter_events())


def test_an_acp_tool_call_whose_input_nests_past_the_recursion_limit_is_reported(tmp_path):
    events = _shown(_acp_turn(tmp_path, _acp_tool_call(json.dumps(_nested(_DEEP)))))

    assert [event.event_type for event in events] == [TURN_STARTED, TOOL_USE, TURN_COMPLETED]
    value = events[1].payload["input"]
    for _ in range(_DEEP):
        value = value[0]
    assert value == "leaf"


@pytest.mark.parametrize("levels", _TOO_DEEP_LEVELS)
def test_an_acp_tool_call_nested_past_the_bound_is_reported_with_the_notice(tmp_path, levels):
    lists = levels - 3  # the line, its params and the update
    events = _shown(_acp_turn(tmp_path, _acp_tool_call("[" * lists + "]" * lists)))

    assert [event.event_type for event in events] == [TURN_STARTED, TOOL_USE, TURN_COMPLETED]
    assert _lists_around_the_notice(events[1].payload["input"]) == MAX_CLI_LINE_DEPTH - 3


def test_an_acp_turn_whose_answer_nests_past_the_bound_completes(tmp_path):
    process = _AcpProcess(*_opened())
    # The line and its result hold the ``deep`` arrays.
    answer = _answer("prompt-3", {"stopReason": "end_turn", "deep": None})
    process.feed.append(_with_deep(answer, _PAST_THE_BOUND - 2))
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    events = _Background(lambda: list(turn.iter_events())).result("the ACP turn did not complete")

    assert [event.event_type for event in _shown(events)] == [TURN_STARTED, TURN_COMPLETED]


def test_acp_content_nested_past_the_recursion_limit_is_read_as_its_text(tmp_path):
    process = _AcpProcess(
        *_opened(),
        _update(
            "tool_call",
            toolCallId="t1",
            title="Run",
            status="completed",
            content=_nested(_DEEP, {"type": "text", "text": "ran"}),
        ),
        _update(
            "agent_message_chunk",
            messageId="m1",
            content=_nested(_DEEP, {"type": "text", "text": "All green."}),
        ),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    events = _shown(list(turn.iter_events()))

    results = [event.payload["content"] for event in events if event.event_type == TOOL_RESULT]
    messages = [event.payload["text"] for event in events if event.event_type == MESSAGE]
    assert results == ["ran"]
    assert messages == ["All green."]
    assert events[-1].event_type == TURN_COMPLETED

"""What a driver leaves the runner to cut, and what the runner keeps of it."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_acp_session import (
    _MODEL,
    _AcpProcess,
    _answer,
    _initialized,
    _opened,
    _session,
    _text,
    _update,
)
from tests.unit.test_live_sessions import (
    _RESULT,
    _codex_turn,
    _live,
    _LiveProcess,
    _pi_turn,
    _turn_lines,
)
from tests.unit.test_runtime_context_events import _bridge_turn, _event
from tests.unit.test_secret_redaction import STRADDLED, held_pieces

from cloud_agent_host.cli_events.normalized_event import (
    RAW_TEXT_CHARS,
    TEXT_LIMITS,
    cut_by_runner,
    cut_once_masked,
    raw_payload,
    sent_whole_chars,
)
from cloud_agent_host.drivers import DriverError, TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.codex.session import _raw_row as _codex_raw_row
from cloud_agent_host.runtimes.http_bridge.session import _raw_row as _bridge_raw_row
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.event_payloads import TRUNCATION_NOTICE
from cloud_agent_shared.secret_redaction import SecretRedactor

#: How far into the value each cut falls: the fewest characters a piece holds,
#: and all but that many.
_INSIDE = (12, len(STRADDLED) - 12)


def _across(limit: int, inside: int, *, lead: int = 0) -> str:
    """A field's text after its first ``lead`` characters, with the value across both its cuts."""
    bound = sent_whole_chars(limit) - lead
    first = "x" * (limit - lead - inside) + STRADDLED
    text = first + "y" * (bound - len(first) - inside) + STRADDLED + "z" * 100
    assert held_pieces(text[: limit - lead]) and held_pieces(text[:bound][-inside:])
    return text


def _stored(payload: dict[str, Any], field: str, limit: int) -> dict[str, Any]:
    """What the runner stores of a driver's ``payload``, which left ``field`` to it at ``limit``."""
    assert payload[TEXT_LIMITS] == {field: limit}
    assert payload[field].endswith(TRUNCATION_NOTICE)
    redactor = SecretRedactor({"API_KEY": STRADDLED})
    stored = redactor.payload(cut_once_masked(payload, redactor))
    assert TEXT_LIMITS not in stored
    assert len(stored[field]) == limit
    assert held_pieces(json.dumps(stored)) == []
    return stored


def _one(events: list[Any], event_type: str, phase: str | None) -> dict[str, Any]:
    """The payload of the one ``event_type`` event (of that ``phase``) a turn reported."""
    (payload,) = [
        event.payload
        for event in events
        if event.event_type == event_type and event.payload.get("phase") == phase
    ]
    return payload


def test_a_field_within_its_limit_is_left_as_it_is():
    payload = {"text": "x" * 10, "content": 5, "phase": "result"}

    assert cut_by_runner(payload, text=10, content=4, detail=1) is payload
    assert cut_once_masked(payload, SecretRedactor({"API_KEY": STRADDLED})) is payload


def test_a_longer_field_goes_whole_up_to_its_bound_then_cut_with_the_notice():
    """Each field is named with its own limit; the runner keeps that much of each."""
    whole = "s" * sent_whole_chars(4000)
    longer = "e" * (sent_whole_chars(500) + 1)
    payload = cut_by_runner(
        {"summary_text": whole, "text": longer, "chars": 7, "label": "l" * 9},
        summary_text=4000,
        text=500,
        label=10,
    )

    assert payload == {
        "summary_text": whole,
        "text": longer[:-1] + TRUNCATION_NOTICE,
        "chars": 7,
        "label": "l" * 9,
        TEXT_LIMITS: {"summary_text": 4000, "text": 500},
    }
    assert cut_once_masked(payload, SecretRedactor({})) == {
        "summary_text": "s" * 4000,
        "text": "e" * 500,
        "chars": 7,
        "label": "l" * 9,
    }


@pytest.mark.parametrize("inside", _INSIDE)
def test_neither_cut_keeps_a_piece_of_a_value_it_falls_in(inside):
    """The runner's cut follows masking; the notice makes masking see the driver's."""
    text = _across(100, inside)
    payload = cut_by_runner({"text": text}, text=100)
    redactor = SecretRedactor({"API_KEY": STRADDLED})

    assert payload["text"] == text[: sent_whole_chars(100)] + TRUNCATION_NOTICE
    assert held_pieces(redactor.text(payload["text"])) == []
    _stored(payload, "text", 100)


@pytest.mark.parametrize("limits", [None, {"text": "100"}])
def test_limits_the_runner_cannot_read_cut_nothing(limits):
    """No driver names them so; the key is dropped all the same."""
    payload = {"text": "x" * 200, "other": 5, TEXT_LIMITS: limits}

    assert cut_once_masked(payload, SecretRedactor({})) == {"text": "x" * 200, "other": 5}


@pytest.mark.parametrize("inside", _INSIDE)
def test_a_raw_line_is_cut_only_where_masking_sees_the_cut(inside):
    """The runner keeps ``RAW_TEXT_CHARS`` of a raw line once masked, so the line goes whole."""
    line = _across(RAW_TEXT_CHARS, inside)
    event = ClaudeCodeRuntime().parse_event(line)

    assert event is not None and event.payload == raw_payload(line, reason="not json")
    assert _stored(event.payload, "text", RAW_TEXT_CHARS)["reason"] == "not json"
    # Every adapter's raw row carries its line the same way.
    assert _codex_raw_row({}, line, {}).payload == raw_payload(
        line, protocol="codex-app-server", notification={}
    )
    assert _bridge_raw_row(line).payload == raw_payload(line)


#: Each Codex event that leaves a field to the runner: the notification that
#: carries the value, the event and its field, and how much of it is kept.
_CODEX = {
    "tool output": (
        lambda value: {
            "method": "item/completed",
            "params": {
                "item": {
                    "type": "commandExecution",
                    "id": "cmd-1",
                    "aggregatedOutput": value,
                    "exitCode": 1,
                }
            },
        },
        "tool_result",
        "content",
        4000,
    ),
    "reasoning": (
        lambda value: {
            "method": "item/completed",
            "params": {"item": {"type": "reasoning", "id": "r-1", "summary": [value]}},
        },
        "thinking",
        "text",
        4000,
    ),
    "diff": (
        lambda value: {"method": "turn/diff/updated", "params": {"diff": value}},
        "diff",
        "text",
        4000,
    ),
    "turn error": (
        lambda value: {
            "method": "error",
            "params": {"error": {"message": value}, "willRetry": False, "turnId": "turn-a"},
        },
        "error",
        "text",
        2000,
    ),
}


@pytest.mark.parametrize("inside", _INSIDE[:1])
@pytest.mark.parametrize("case", sorted(_CODEX))
def test_codex_leaves_each_cut_to_the_runner(tmp_path, case, inside):
    notification, event_type, field, limit = _CODEX[case]
    process, turn = _codex_turn(tmp_path)
    process.feed = _turn_lines(
        notification(_across(limit, inside)),
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "failed"}}},
    )

    _stored(_one(list(turn.iter_events()), event_type, None), field, limit)


#: Each OpenCode or Kilo event that leaves a field to the runner: the bridge
#: lines that carry the value, the event, its phase and field, and how much of
#: the field is kept.
_BRIDGE = {
    "reasoning": (
        lambda turn_id, value: [
            _event(
                turn_id,
                "message.part.updated",
                {
                    "part": {
                        "id": "r-1",
                        "messageID": "a-1",
                        "type": "reasoning",
                        "text": value,
                        "time": {"start": 1, "end": 2},
                    }
                },
            )
        ],
        "thinking",
        None,
        "text",
        4000,
    ),
    "tool output": (
        lambda turn_id, value: [
            _event(
                turn_id,
                "message.part.updated",
                {
                    "part": {
                        "id": "p-1",
                        "callID": "c-1",
                        "type": "tool",
                        "tool": "bash",
                        "state": {"status": "completed", "input": {}, "output": value},
                    }
                },
            )
        ],
        "tool_result",
        None,
        "content",
        4000,
    ),
    "session error": (
        lambda turn_id, value: [
            _event(turn_id, "session.error", {"error": {"name": "E", "data": {"message": value}}})
        ],
        "error",
        None,
        "text",
        2000,
    ),
    "bridge failure": (
        lambda _turn_id, value: [{"bridge": "fatal", "detail": value}],
        "error",
        None,
        "text",
        2000,
    ),
    "injected text": (
        lambda turn_id, value: [
            _event(turn_id, "message.updated", {"info": {"id": "u-1", "role": "user"}}),
            _event(
                turn_id,
                "message.part.updated",
                {
                    "part": {
                        "id": "s-1",
                        "messageID": "u-1",
                        "type": "text",
                        "text": value,
                        "synthetic": True,
                    }
                },
            ),
        ],
        "lifecycle",
        "context_injection",
        "text",
        4000,
    ),
}


@pytest.mark.parametrize("inside", _INSIDE[:1])
@pytest.mark.parametrize("case", sorted(_BRIDGE))
@pytest.mark.parametrize("runtime", [OpencodeRuntime])
def test_the_http_bridge_leaves_each_cut_to_the_runner(tmp_path, runtime, case, inside):
    lines, event_type, phase, field, limit = _BRIDGE[case]
    process, turn, turn_id = _bridge_turn(tmp_path, runtime)
    process.feed = _turn_lines(
        *lines(turn_id, _across(limit, inside)),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )

    stored = _stored(_one(list(turn.iter_events()), event_type, phase), field, limit)
    if case in {"tool output", "injected text"}:
        # The preview still says it is one.
        assert stored["truncated"] is True


#: Each pi event that leaves a field to the runner: the lines that carry the
#: value after pi took the prompt, the event, its phase and field, and how much
#: of the field is kept.
_PI = {
    "reasoning": (
        lambda value: [
            {
                "type": "message_update",
                "assistantMessageEvent": {
                    "type": "thinking_end",
                    "contentIndex": 0,
                    "content": value,
                },
            },
            {"type": "message_end", "message": {"role": "assistant", "responseId": "r-1"}},
        ],
        "thinking",
        None,
        "text",
        4000,
    ),
    "tool output": (
        lambda value: [
            {
                "type": "message_end",
                "message": {
                    "role": "toolResult",
                    "toolCallId": "c-1",
                    "toolName": "bash",
                    "isError": True,
                    "content": value,
                },
            }
        ],
        "tool_result",
        None,
        "content",
        4000,
    ),
    "agent error": (
        lambda value: [
            {
                "type": "agent_end",
                "messages": [{"role": "assistant", "stopReason": "error", "errorMessage": value}],
            }
        ],
        "error",
        None,
        "text",
        4000,
    ),
    "compaction summary": (
        lambda value: [
            {
                "type": "compaction_end",
                "reason": "threshold",
                "result": {"summary": value, "tokensBefore": 10},
            }
        ],
        "lifecycle",
        "compact_boundary",
        "summary_text",
        4000,
    ),
    "compaction error": (
        lambda value: [
            {"type": "compaction_end", "reason": "overflow", "aborted": True, "errorMessage": value}
        ],
        "lifecycle",
        "compaction_aborted",
        "text",
        500,
    ),
    "retried error": (
        lambda value: [
            {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3, "errorMessage": value},
            {"type": "agent_start"},
        ],
        "lifecycle",
        "api_retry",
        "message",
        500,
    ),
    "injected text": (
        lambda value: [
            {
                "type": "message_end",
                "message": {"role": "custom", "customType": "rules", "content": value},
            }
        ],
        "lifecycle",
        "context_injection",
        "text",
        4000,
    ),
}


_PI_ENDS = {"type": "agent_end", "messages": [{"role": "assistant", "stopReason": "stop"}]}


@pytest.mark.parametrize("inside", _INSIDE[:1])
@pytest.mark.parametrize("case", [*sorted(_PI), "refused prompt"])
def test_pi_leaves_each_cut_to_the_runner(tmp_path, case, inside):
    process, turn, prompt_id = _pi_turn(tmp_path)
    if case == "refused prompt":
        # pi refused the prompt before it ran.
        event_type, phase, field, limit = "error", None, "text", 2000
        refused = {"id": prompt_id, "type": "response", "command": "prompt", "success": False}
        process.feed = _turn_lines({**refused, "error": _across(limit, inside)})
    else:
        lines, event_type, phase, field, limit = _PI[case]
        process.feed = _turn_lines(
            {"id": prompt_id, "type": "response", "command": "prompt", "success": True},
            *lines(_across(limit, inside)),
            # Only the last run's error is the turn's.
            *([] if case == "agent error" else [_PI_ENDS]),
        )

    _stored(_one(list(turn.iter_events()), event_type, phase), field, limit)


#: What Grok Build's error quotes ahead of the agent's message.
_ACP_LEAD = "Grok Build could not run the turn: "
#: Each ACP event that leaves a field to the runner: what the agent sends with
#: the value, the event, its phase and field, how much of the field is kept, and
#: how much of that comes ahead of the value.
_ACP = {
    "reasoning": (
        lambda value: [
            _update("agent_thought_chunk", content=_text(value[:9000])),
            _update("agent_thought_chunk", content=_text(value[9000:])),
            _answer("prompt-3", {"stopReason": "end_turn"}),
        ],
        "thinking",
        None,
        "text",
        4000,
        0,
    ),
    "plan": (
        lambda value: [
            _update("plan", entries=[{"content": value, "status": "pending"}]),
            _answer("prompt-3", {"stopReason": "end_turn"}),
        ],
        "thinking",
        None,
        "text",
        4000,
        len("Plan:\n- [ ] "),
    ),
    "tool name": (
        lambda value: [
            _update("tool_call", toolCallId="t-1", title=value),
            _answer("prompt-3", {"stopReason": "end_turn"}),
        ],
        "tool_use",
        None,
        "name",
        200,
        0,
    ),
    "finished tool's name": (
        lambda value: [
            _update("tool_call", toolCallId="t-1", title=value),
            _update("tool_call_update", toolCallId="t-1", status="completed", rawOutput="ok"),
            _answer("prompt-3", {"stopReason": "end_turn"}),
        ],
        "tool_result",
        None,
        "name",
        200,
        0,
    ),
    "tool output": (
        lambda value: [
            _update("tool_call", toolCallId="t-1", title="Run", status="failed", rawOutput=value),
            _answer("prompt-3", {"stopReason": "end_turn"}),
        ],
        "tool_result",
        None,
        "content",
        4000,
        0,
    ),
    "session title": (
        lambda value: [
            _update("session_info_update", title=value),
            _answer("prompt-3", {"stopReason": "end_turn"}),
        ],
        "lifecycle",
        "session_title",
        "title",
        200,
        0,
    ),
    "prompt error": (
        lambda value: [_answer("prompt-3", error={"code": -32603, "message": value})],
        "error",
        None,
        "text",
        len(_ACP_LEAD) + 500,
        len(_ACP_LEAD),
    ),
}


@pytest.mark.parametrize("inside", _INSIDE[:1])
@pytest.mark.parametrize("case", sorted(_ACP))
def test_acp_leaves_each_cut_to_the_runner(tmp_path, case, inside):
    lines, event_type, phase, field, limit, lead = _ACP[case]
    session, _ = _session(
        _AcpProcess(*_opened(), *lines(_across(limit, inside, lead=lead))), tmp_path
    )

    events = list(session.start_turn(TurnInput(prompt="go", model=_MODEL)).iter_events())

    stored = _stored(_one(events, event_type, phase), field, limit)
    if case == "prompt error":
        assert stored[field].startswith(_ACP_LEAD)


@pytest.mark.parametrize("inside", _INSIDE)
def test_the_error_of_a_request_acp_refuses_is_masked_before_it_is_cut(tmp_path, inside):
    """It fails the start, so its text leaves the sandbox manager in no event."""
    error = {"code": -32603, "message": "x" * (500 - inside) + STRADDLED}
    session, _ = _session(
        _AcpProcess(_initialized(), _answer("session-new-2", error=error)),
        tmp_path,
        secrets={"API_KEY": STRADDLED},
    )

    with pytest.raises(DriverError) as refused:
        session.start_turn(TurnInput(prompt="go", model=_MODEL))

    lead, _, message = str(refused.value).partition(": ")
    assert lead == "Grok Build refused session/new"
    assert message == ("x" * (500 - inside) + "[secret:API_KEY]")[:500]


#: Each Claude Code line that leaves a field to the runner, before the result
#: that ends the turn: the lines that carry the value, the event, its phase and
#: field, and how much of the field is kept.
_CLAUDE = {
    "session title": (
        lambda value: [
            {"type": "system", "subtype": "session_title_changed", "title": value},
            _RESULT,
        ],
        "lifecycle",
        "session_title",
        "title",
        200,
    ),
    "error result": (
        lambda value: [{"type": "result", "subtype": "success", "is_error": True, "result": value}],
        "error",
        None,
        "text",
        2000,
    ),
    "compaction summary": (
        lambda value: [
            {
                "type": "system",
                "subtype": "compact_boundary",
                "compact_metadata": {"preserved_segment": {"anchor_uuid": "u-sum"}},
            },
            {
                "type": "user",
                "uuid": "u-sum",
                "isSynthetic": True,
                "message": {"role": "user", "content": value},
            },
            _RESULT,
        ],
        "lifecycle",
        "compaction_summary",
        "text",
        4000,
    ),
    "injected text": (
        lambda value: [
            {"type": "user", "isMeta": True, "message": {"role": "user", "content": value}},
            _RESULT,
        ],
        "lifecycle",
        "context_injection",
        "text",
        4000,
    ),
}


@pytest.mark.parametrize("inside", _INSIDE[:1])
@pytest.mark.parametrize("case", sorted(_CLAUDE))
def test_claude_code_leaves_each_cut_to_the_runner(tmp_path, case, inside):
    lines, event_type, phase, field, limit = _CLAUDE[case]
    process = _LiveProcess()
    context, _spawned = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    process.feed = _turn_lines(*lines(_across(limit, inside)))

    events = list(session.start_turn(TurnInput(prompt="go", model="glm-5.1")).iter_events())

    stored = _stored(_one(events, event_type, phase), field, limit)
    if case not in {"error result", "session title"}:
        assert stored["truncated"] is True

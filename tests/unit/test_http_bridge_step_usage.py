"""How the model requests of an OpenCode or Kilo turn become ``usage`` events.

The events are those of the pinned servers (OpenCode 1.18.9, Kilo 7.4.17).
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.test_http_bridge_turn_errors import BOTH, Server, _message, _of
from tests.unit.test_live_sessions import _turn_lines
from tests.unit.test_runtime_context_events import _bridge_turn, _event

from cloud_agent_shared.step_usage import stored_step_usage

COUNTED = {"input": 2900, "output": 50, "reasoning": 10, "cache": {"read": 100, "write": 7}}
NOTHING = {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}
TASK = {
    "id": "p-task",
    "messageID": "m-1",
    "type": "tool",
    "tool": "task",
    "callID": "call-task",
    "state": {"status": "running", "input": {}, "metadata": {"sessionId": "session-child"}},
}


def _finished(part_id: str, message_id: str, session: str, tokens: Any = COUNTED, **fields: Any):
    part = {"id": part_id, "messageID": message_id, "sessionID": session, "type": "step-finish"}
    return {**part, "reason": "stop", "tokens": tokens, **fields}


def _usage(part_id: str, **owner: str) -> dict[str, Any]:
    return {
        "input_tokens": 2900,
        "output_tokens": 60,
        "cache_read_tokens": 100,
        "cache_write_tokens": 7,
        "reasoning_output_tokens": 10,
        "usage_id": f"step:{part_id}",
        "text": "2900 in / 60 out tokens",
        **owner,
    }


def _stored(tmp_path, runtime, *lines) -> tuple[list[Any], Any]:
    process, turn, turn_id = _bridge_turn(tmp_path, runtime)
    settled = {"bridge": "settled", "turn_id": turn_id, "status": "completed"}
    process.feed = _turn_lines(*(line(turn_id) for line in lines), settled)
    return list(turn.iter_events()), turn


def _updated(part: dict[str, Any]):
    return lambda turn_id: _event(turn_id, "message.part.updated", {"part": part})


@BOTH
def test_a_turns_own_a_compactions_and_a_subagents_requests_are_counted(tmp_path, runtime):
    events, turn = _stored(
        tmp_path,
        runtime,
        lambda turn_id: _message(turn_id, "m-1"),
        _updated(TASK),
        # A subagent's cut answer is no reason for the turn to fail.
        _updated(_finished("p-child", "m-child", "session-child", reason="length")),
        _updated(_finished("p-other", "m-other", "session-unnamed")),
        _updated(_finished("p-1", "m-1", "session-a")),
        lambda turn_id: _message(turn_id, "m-summary", summary=True, mode="compaction"),
        _updated(_finished("p-summary", "m-summary", "session-a")),
    )

    assert _of(events, "usage") == [
        _usage("p-child", parent_tool_use_id="call-task"),
        _usage("p-other", agent_thread_id="session-unnamed"),
        _usage("p-1"),
        _usage("p-summary"),
    ]
    assert _of(events, "error") == []
    assert turn.wait().status == "completed"


@BOTH
def test_a_request_without_counts_stays_unknown(tmp_path, runtime):
    events, _ = _stored(
        tmp_path,
        runtime,
        lambda turn_id: _message(turn_id, "m-1"),
        _updated(_finished("p-child", "m-child", "session-child", NOTHING)),
        _updated(_finished("p-1", "m-1", "session-a", NOTHING)),
    )

    assert _of(events, "usage") == []
    assert len([row for row in _of(events, "raw") if "step-finish" in row["text"]]) == 1


@pytest.mark.parametrize("runtime", ["opencode", "kilo"])
def test_the_bridge_forwards_the_requests_of_the_turns_own_subagents(runtime):
    server = Server(runtime)
    server.event("message.part.updated", part=TASK)
    step = _finished("p-child", "m-child", "session-child")
    server.event("message.part.updated", session="session-child", part=step)
    server.event("message.part.updated", session="session-of-another", part=step)
    text = {"id": "p-text", "type": "text", "text": "the subagent's words"}
    server.event("message.part.updated", session="session-child", part=text)

    forwarded = [line["event"]["properties"] for line in server.emitted if "event" in line]
    assert [
        (event["sessionID"], event["part"]["id"])
        for event in forwarded
        if event["sessionID"] != "session-a"
    ] == [("session-child", "p-child")]


@pytest.mark.parametrize(
    "text",
    [
        "",
        '{"event":{"type":"message.part.updated","properties":{"part":{"type":"step-finish"',
        '{"event":{"type":"message.part.updated","properties":{"part":[]}}}',
        '{"event":{"type":"message.part.updated","properties":{"part":{"type":"step-finish"}}}}',
        '{"event":{"type":"message.updated","properties":{"part":{"type":"step-finish"}}}}',
    ],
)
def test_a_stored_line_without_a_steps_counts_has_no_usage(text):
    assert stored_step_usage(text) is None

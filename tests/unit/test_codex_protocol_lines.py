"""How one Codex app-server line becomes an event, for the lines a usual turn does not send."""

from __future__ import annotations

import json

import pytest
from tests.unit.test_live_sessions import _codex_turn


def _event(turn, line):
    (event,) = turn.events_for_line(line if isinstance(line, str) else json.dumps(line))
    return event


def _on_thread(method, **params):
    return {"method": method, "params": {"threadId": "thread-a", **params}}


def _question(native_id, **params):
    question = {
        "id": "approach",
        "header": "Approach",
        "question": "Which approach?",
        "options": [{"label": "A", "description": "First"}],
    }
    request = _on_thread("item/tool/requestUserInput", turnId="turn-a", questions=[question])
    request["params"].update(params)
    return {"id": native_id, **request}


@pytest.mark.parametrize("line", ["not json", "[1, 2]", '"text"', "null", ""])
def test_a_line_that_is_no_json_object_is_kept_as_a_line(tmp_path, line):
    _process, turn = _codex_turn(tmp_path)
    event = _event(turn, line)
    assert (event.event_type, event.payload, event.raw_line) == ("line", {}, line)


@pytest.mark.parametrize(
    "notification",
    [
        _on_thread("some/newNotification", value=1),
        {"method": "turn/started", "params": "not an object"},
        {"method": None, "params": None},
        {"id": "late-1", "result": {}},
        _on_thread("item/completed", item={"type": "fileChange", "id": "f"}),
        _on_thread("item/started", item={"type": "agentMessage", "id": "m"}),
        _on_thread("item/agentMessage/delta", delta="no item named"),
        _on_thread("thread/tokenUsage/updated", turnId="turn-a", tokenUsage={"last": {}}),
        _on_thread("error", error={"codexErrorInfo": "other"}),
        _on_thread("error", error="not an object"),
        _on_thread("serverRequest/resolved", requestId=True),
    ],
)
def test_a_notification_with_no_event_of_its_own_is_stored_as_it_came(tmp_path, notification):
    process, turn = _codex_turn(tmp_path)
    sent = len(process.sent)
    line = json.dumps(notification)
    event = _event(turn, line)
    assert event.event_type == "raw"
    assert event.payload == {
        "text": line,
        "protocol": "codex-app-server",
        "notification": notification,
    }
    assert len(process.sent) == sent


def test_a_finished_item_that_is_no_object_fails_the_turn(tmp_path):
    """It may have been the answer, so it is not stored as if it had only reported."""
    process, turn = _codex_turn(tmp_path)
    sent = len(process.sent)
    line = json.dumps(_on_thread("item/completed", item="not an object"))
    event = _event(turn, line)
    assert (event.event_type, event.raw_line) == ("error", line)
    assert "could not be read" in event.payload["text"]
    assert len(process.sent) == sent

    end = _on_thread("turn/completed", turn={"id": "turn-a", "status": "completed"})
    process.feed.append(json.dumps(end))
    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("failed", True)


def test_a_json_rpc_error_without_a_message_reads_as_the_error_itself(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    for error, text in (({"code": -1}, "{'code': -1}"), ("refused", "refused")):
        event = _event(turn, {"id": "late-1", "error": error})
        assert (event.event_type, event.payload) == ("error", {"text": text, "error": error})


@pytest.mark.parametrize("item_type", ["commandExecution", "mcpToolCall"])
def test_a_tool_item_without_an_id_is_reported_when_it_starts_only(tmp_path, item_type):
    _process, turn = _codex_turn(tmp_path)
    item = {"type": item_type, "arguments": {"n": 1}, "server": "session"}
    started = _event(turn, _on_thread("item/started", item=item))
    server = {"mcp_server": "session"} if item_type == "mcpToolCall" else {}
    assert started.event_type == "tool_use"
    assert started.payload == {"name": item_type, "id": None, "input": {"n": 1}, **server}
    assert _event(turn, _on_thread("item/updated", item=item)).event_type == "raw"
    assert turn.reported_tools == set()


def test_a_failed_command_is_an_error_with_its_exit_code(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    item = {"type": "commandExecution", "id": "c", "exitCode": 2, "aggregatedOutput": "no"}
    event = _event(turn, _on_thread("item/completed", item=item))
    assert event.event_type == "tool_result"
    assert event.payload == {
        "tool_use_id": "c",
        "is_error": True,
        "content": "no",
        "exit_code": 2,
    }


def test_a_message_without_an_id_names_no_item_or_preview(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    item = {"type": "agentMessage", "text": "Done"}
    event = _event(turn, _on_thread("item/completed", item=item))
    assert (event.event_type, event.payload) == ("message", {"text": "Done"})


@pytest.mark.parametrize("method", ["turn/diff/updated", "turn/diffUpdated"])
def test_both_spellings_of_the_diff_notification_are_a_diff(tmp_path, method):
    _process, turn = _codex_turn(tmp_path)
    event = _event(turn, _on_thread(method, diff="+a"))
    assert (event.event_type, event.payload) == ("diff", {"text": "+a"})


def test_a_completion_naming_no_turn_has_no_status(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    event = _event(turn, _on_thread("turn/completed"))
    assert (event.event_type, event.payload) == ("lifecycle", {"phase": "result", "status": None})


@pytest.mark.parametrize(
    "stale", [{"threadId": "other"}, {"turnId": "other"}, {"questions": []}, {"questions": None}]
)
def test_a_stale_or_empty_question_is_refused_on_the_wire(tmp_path, stale):
    process, turn = _codex_turn(tmp_path)
    assert _event(turn, _question(41, **stale)).event_type == "raw"
    assert turn.pending_questions() == []
    assert json.loads(process.sent[-1]) == {
        "id": 41,
        "error": {"code": -32602, "message": "Invalid or stale user question request."},
    }


@pytest.mark.parametrize("native_id", [None, True, 1.5])
def test_a_question_with_no_usable_id_is_neither_asked_nor_answered(tmp_path, native_id):
    process, turn = _codex_turn(tmp_path)
    sent = len(process.sent)
    assert _event(turn, _question(native_id)).event_type == "raw"
    assert turn.pending_questions() == []
    assert len(process.sent) == sent


def test_a_question_resolved_on_another_thread_stays_pending(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    _event(turn, _question(41))
    resolved = _on_thread("serverRequest/resolved", requestId=41)
    resolved["params"]["threadId"] = "other"
    assert _event(turn, resolved).event_type == "raw"
    assert len(turn.pending_questions()) == 1


def test_only_named_threads_are_tied_to_the_spawn_that_lists_them(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    spawn = {"type": "collabAgentToolCall", "id": "call-spawn", "tool": "spawnAgent"}
    receivers = [None, "", 7, "child"]
    _event(turn, _on_thread("item/completed", item={**spawn, "receiverThreadIds": receivers}))
    # The first spawn that names a thread stays its owner.
    again = {**spawn, "id": "call-later", "receiverThreadIds": ["child"]}
    _event(turn, _on_thread("item/completed", item=again))
    message = {"type": "agentMessage", "id": "m", "text": "hi"}
    owners = []
    for thread in ("child", "stranger"):
        said = {"method": "item/completed", "params": {"threadId": thread, "item": message}}
        payload = _event(turn, said).payload
        owners.append((payload["agent_thread_id"], payload.get("parent_tool_use_id")))
    assert owners == [("child", "call-spawn"), ("stranger", None)]

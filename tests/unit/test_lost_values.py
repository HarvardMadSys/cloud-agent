"""What the search for values that no record has finds, in recorded turns and beside them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.lost_values import LostValues
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.records import ATTEMPT, Grow, Note, Open

TURNS = sorted((Path(__file__).parents[1] / "fixtures" / "trajectory_events").glob("*.json"))
#: Codex names both in the line of the prompt, which the shorter recordings leave out.
_IN_THE_PROMPT = {"raw notification.params.threadId", "raw notification.params.turnId"}


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
def test_the_log_of_a_recorded_turn_has_every_value_of_its_events(path: Path) -> None:
    turn = json.loads(path.read_text())
    reader, values = EventReader(turn["runtime"]), LostValues()
    for event in turn["events"]:
        reader.read(ReportedEvent(event["event_type"], event["payload"]))
        values.look(event["event_type"], event["payload"], reader.take())
    assert values.lost().keys() <= _IN_THE_PROMPT


def test_the_log_has_what_the_recorded_turns_do_not_show() -> None:
    injected = {"producer": "memory", "items": 3, "chars": 813, "ascii": 811, "cjk": 1}
    piece = {"protocol": "reply-preview", "preview_id": "m:0", "delta": "Hal"}
    request = {"model": "m", "outcome": "failed", "status_code": 500}
    events = [
        ("lifecycle", {"phase": "started", "context_injections": [injected]}),
        ("raw", piece),
        ("message", {"text": "Half", "preview_id": "m:0", "block_ms": 1234}),
        ("message", {"text": "Renamed.", "usage": None, "usage_id": "own"}),
        ("lifecycle", {"phase": "cancelled_by_owner"}),
        ("model_request", request),
    ]
    reader, values = EventReader("claude-code"), LostValues()
    for event_type, payload in events:
        reader.read(ReportedEvent(event_type, payload))
        values.look(event_type, payload, reader.take())
    assert values.lost() == {}
    # It was cut by the owner's Stop, but it had failed.
    last = reader._spans[max(reader._spans)]
    assert (last.kind, last.state) == ("request", "stopped")


def test_a_number_of_a_span_is_no_value_of_an_event() -> None:
    values = LostValues()
    values.look("usage", {"exit_code": 0, "count": 7}, [Open(no=7, kind="tool", parent=0)])
    assert values.lost() == {"usage count": 1, "usage exit_code": 1}


def test_a_value_is_named_by_where_it_was_and_not_by_what_it_is() -> None:
    values = LostValues()
    call = Open(no=1, kind="tool", input={"path": "a.py"})
    said = {"input": {"path": "a.py", "secret": "words"}, "cost": 2, "ok": True, "note": None}
    values.look("tool_use", said, [call])
    values.look("tool_use", {"cost": 3}, [])
    assert values.lost() == {"tool_use cost": 2, "tool_use input": 1, "tool_use ok": 1}


def test_what_events_repeat_need_be_in_the_log_once() -> None:
    values = LostValues()
    values.look("usage", {"usage_id": "m1", "cut": True}, [])
    values.look("usage", {}, [Note(no=ATTEMPT, data={"id": "m1", "whole": True})])
    # That something else is true says nothing of it.
    assert values.lost() == {"usage cut": 1}


def test_a_line_of_json_is_looked_for_by_its_values() -> None:
    line = {"seconds": 4, "said": 'a "quoted"\nword'}
    values = LostValues()
    values.look("log", line, [Grow(no=1, text=f"{json.dumps(line)}\n")])
    values.look("raw", {"line": json.dumps(line)}, [Note(no=ATTEMPT, data=line)])
    values.look("raw", {"line": json.dumps({"seconds": 5})}, [])
    assert values.lost() == {"raw line.seconds": 1}


def test_a_line_of_any_depth_is_looked_through() -> None:
    line = f'{"[" * 900}"deep"{"]" * 900}'
    values = LostValues()
    values.look("tool_result", {"content": line}, [])
    values.look("tool_result", {"content": line}, [Note(no=ATTEMPT, data={"found": "deep"})])
    assert values.lost() == {}

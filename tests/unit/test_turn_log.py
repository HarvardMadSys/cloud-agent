"""The log that a host writes of its turn, and what it makes of things that cannot be logged."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_trajectory_events import NOON, TURNS

from cloud_agent_host.stream_redaction import Row
from cloud_agent_host.turn_log import TurnLog
from cloud_agent_shared.event_payloads import (
    FLATTENING_NOTICE,
    MAX_EVENT_PAYLOAD_BYTES,
    MAX_EVENT_PAYLOAD_DEPTH,
    NUMBER_NOTICE,
    TRUNCATION_NOTICE,
)
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.records import ATTEMPT, read_record
from cloud_agent_shared.trajectory.spans import fold

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from cloud_agent_shared.trajectory.records import Record


def _read(records: Iterable[bytes]) -> list[Record]:
    return [read_record(json.loads(record)) for record in records]


def _one(event_type: str, payload: dict[str, Any], at: datetime | None = NOON) -> Any:
    """The only record of a turn's only event."""
    (record,) = _read(TurnLog("claude-code").event(Row(event_type, payload, at)))
    return record


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
def test_a_host_logs_a_turn_as_the_control_plane_reads_its_events(path: Path) -> None:
    turn = json.loads(path.read_text())
    rows = [
        Row(
            event["event_type"],
            event["payload"],
            datetime.fromisoformat(event["at"]) if event["at"] else NOON,
        )
        for event in turn["events"]
    ]
    reader, log = EventReader(turn["runtime"]), TurnLog(turn["runtime"])
    for row in rows:
        reader.read(row)

    assert _read(record for row in rows for record in log.event(row)) == reader.records


# ── what is measured of a turn ────────────────────────────────────────


def test_what_a_sandbox_measured_belongs_to_the_calls_that_the_log_has() -> None:
    log = TurnLog("claude-code")
    told = [Row("tool_use", {"id": name, "name": "Bash"}, NOON) for name in "ab"]
    told += [Row("tool_result", {"tool_use_id": name, "content": ""}, NOON) for name in "ba"]
    written = [record for row in told for record in log.event(row)]
    measured = {
        "tool_calls": [
            {
                "call_seq": 1,
                "tool_use_id": "a",
                "tool_name": "Bash",
                "timing_source": "exact",
                "duration_ms": 7,
            },
            {
                "call_seq": 2,
                "tool_use_id": "b",
                "tool_name": "Bash",
                "timing_source": "exact",
                "duration_ms": 9,
            },
        ],
        "processes": [{"process_seq": 1, "comm": "make", "duration_ms": 5}],
    }
    spans = fold(enumerate(_read(written + log.resources(measured))))

    assert {
        span.facts.get("call_id") or span.name: span.duration_ms
        for span in spans.values()
        if span.kind in {"tool", "process"}
    } == {"a": 7, "b": 9, "make": 5}


def test_the_window_of_a_turns_sandbox_is_kept_on_its_attempt() -> None:
    before = datetime.now(UTC)
    (note,) = _read(TurnLog("claude-code").member_window({"state": "final", "cpu": 1.5}))

    assert (note.no, note.facts) == (ATTEMPT, {"member_window": {"state": "final", "cpu": 1.5}})
    assert before <= note.at <= datetime.now(UTC)


# ── what cannot be kept as it came ────────────────────────────────────


def test_an_event_without_a_time_happened_when_it_was_logged() -> None:
    before = datetime.now(UTC)
    assert before <= _one("lifecycle", {"phase": "a"}, None).at <= datetime.now(UTC)


def _nested(levels: int, leaf: Any = "leaf") -> Any:
    value = leaf
    for _ in range(levels):
        value = [value]
    return value


def _innermost(value: Any) -> tuple[Any, int]:
    """What the innermost of nested arrays holds, and how many of them there are."""
    levels = 0
    while isinstance(value, list):
        (value,), levels = value, levels + 1
    return value, levels


def test_an_input_deeper_than_python_can_walk_is_kept_with_its_depths_as_text() -> None:
    call = _tool_call({"input": _nested(3000)})
    text, levels = _innermost(call.input)
    assert levels == MAX_EVENT_PAYLOAD_DEPTH - 1
    assert text == json.dumps(_nested(3000 - levels)) + FLATTENING_NOTICE


def _tool_call(told: dict[str, Any]) -> Any:
    """The record of a call that is told with ``told``. The answer that it is of comes first."""
    payload = {"id": "toolu_1", "name": "Write", **told}
    _, call = _read(TurnLog("claude-code").event(Row("tool_use", payload, NOON)))
    return call


def test_an_input_past_the_size_bound_is_cut() -> None:
    call = _tool_call({"input": {"content": "x" * (MAX_EVENT_PAYLOAD_BYTES + 1)}})
    assert call.input.endswith(TRUNCATION_NOTICE)
    assert len(call.input) <= MAX_EVENT_PAYLOAD_BYTES


def test_a_number_that_json_cannot_write_is_logged_as_a_notice() -> None:
    told = json.loads('{"a": NaN, "b": [Infinity, -Infinity, 1e999], "c": "NaN\\u0000", "d": 1.5}')
    assert _tool_call({"input": told}).input == {
        "a": NUMBER_NOTICE,
        "b": [NUMBER_NOTICE] * 3,
        "c": "NaN\ufffd",
        "d": 1.5,
    }


def test_a_measurement_without_a_value_that_json_has_is_still_logged() -> None:
    (note,) = _read(TurnLog("claude-code").member_window({"cpu": float("nan"), "of": "\ud800"}))
    json.dumps(note.facts, allow_nan=False).encode()


@pytest.mark.parametrize(
    "tell",
    [
        lambda log: log.resources({"tool_calls": 7}),
        lambda log: log.member_window({"value": object()}),
    ],
    ids=["resources", "window"],
)
def test_a_measurement_that_cannot_be_logged_is_left_out_and_the_log_goes_on(
    tell: Any, caplog: pytest.LogCaptureFixture
) -> None:
    log = TurnLog("claude-code")
    assert tell(log) == []
    assert "left out of its log" in caplog.text
    (record,) = _read(log.event(Row("lifecycle", {"phase": "after"}, NOON)))
    assert record.name == "after"


def test_an_event_that_cannot_be_read_is_kept_as_it_was_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(EventReader, "read", lambda *_args, **_kwargs: 1 / 0)
    record = _one("lifecycle", {"phase": "broken"})
    assert (record.name, record.state) == ("unread", "failed")
    assert record.data == {"event_type": "lifecycle", "payload": {"phase": "broken"}}

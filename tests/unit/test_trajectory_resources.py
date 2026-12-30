"""What a turn's resource report says of the times of its calls and processes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.events.resources import resource_records
from cloud_agent_shared.trajectory.records import Note
from cloud_agent_shared.trajectory.spans import fold

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_shared.trajectory.records import Clock
    from cloud_agent_shared.trajectory.spans import Span

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)
LAUNCHED = {"structured_output": {"backgroundTaskId": "b1"}}


def _turn(*events: tuple[int, str, dict[str, Any]], clock: Clock = "read") -> EventReader:
    """A turn that began at noon, with each event after so many seconds."""
    reader = EventReader("claude-code")
    for after, event_type, payload in ((0, "lifecycle", {"phase": "turn_started"}), *events):
        event = ReportedEvent(event_type, payload, occurred_at=NOON + timedelta(seconds=after))
        reader.read(event, clock=clock)
    return reader


def _call(after: int, **result: Any) -> list[tuple[int, str, dict[str, Any]]]:
    """A call and its result, which came in one upload."""
    return [
        (after, "tool_use", {"id": "a", "name": "Bash"}),
        (after, "tool_result", {"tool_use_id": "a", "content": "x", **result}),
    ]


def _measured(
    reader: EventReader, *, call: Mapping[str, Any] | None = None, **process: Any
) -> tuple[Span, Note | None]:
    """The call or process as a report leaves it, and what the report's note on the call keeps."""
    records = reader.take()
    spans = fold(enumerate(records, 1))
    report = {
        "tool_calls": [{"call_seq": 1, "tool_use_id": "a", "tool_name": "Bash", **call}]
        if call
        else [],
        "processes": [{"process_seq": 1, "comm": "make", **process}] if process else [],
    }
    records += resource_records(report, list(spans.values()), last_no=max(spans))
    after = fold(enumerate(records, 1))
    [span] = (span for span in after.values() if span.kind == ("tool" if call else "process"))
    notes = [record for record in records if isinstance(record, Note) and record.no == span.no]
    return span, notes[-1] if notes else None


@pytest.mark.parametrize(
    ("source", "clock"),
    [pytest.param("exact", "exact", id="measured"), pytest.param("message", "read", id="read")],
)
def test_a_length_without_a_start_counts_from_where_the_call_began(source, clock) -> None:
    """Hosts from before events had times. Storing both at once would make each call take 0 ms."""
    reader = _turn(*_call(5), clock="stored")

    call, note = _measured(reader, call={"timing_source": source, "duration_ms": 45_000})

    assert (call.clock, call.duration_ms) == (clock, 45_000)
    assert call.started_at == NOON + timedelta(seconds=5)
    # The log still says that no start was told.
    assert note is not None and note.data["duration_ms"] == 45_000


def test_what_the_host_read_twice_is_kept_as_it_was() -> None:
    """The report repeats the times that the events of today's hosts have."""
    told = {"timing_source": "message", "started_at": NOON, "duration_ms": 7}

    call, note = _measured(_turn(*_call(5)), call=told)

    assert (call.clock, call.duration_ms) == ("read", 0)
    assert note is not None and note.data["duration_ms"] == 7


@pytest.mark.parametrize("over", [True, False])
def test_the_measured_time_of_background_work_is_that_of_its_launch(over) -> None:
    """The sandbox measures the call until it returns. The work goes on, past the report or not."""
    work = [(60, "lifecycle", {"phase": "background_task_ended", "tool_use_id": "a"})]
    reader = _turn(*_call(5, **LAUNCHED), *(work if over else []))
    told = {"timing_source": "exact", "started_at": NOON, "duration_ms": 150}

    call, _ = _measured(reader, call=told)

    assert (call.facts["returned_ms"], call.facts["returned_exact"]) == (150, True)
    assert (call.clock, call.duration_ms) == ("read", 55_000 if over else None)


@pytest.mark.parametrize(
    ("told", "started_at", "clock"),
    [
        pytest.param({"started_at": NOON}, NOON, "exact", id="with its time"),
        pytest.param(
            {"started_offset_ms": 1_200}, NOON + timedelta(seconds=1.2), "stored", id="counted"
        ),
        pytest.param(
            {"started_offset_ms": 2**50}, NOON + timedelta(days=7), "stored", id="absurdly late"
        ),
        pytest.param({}, None, "exact", id="without either"),
    ],
)
def test_a_process_started_when_the_report_says(told, started_at, clock) -> None:
    process, _ = _measured(_turn(*_call(5)), duration_ms=30, **told)

    assert (process.started_at, process.clock, process.duration_ms) == (started_at, clock, 30)

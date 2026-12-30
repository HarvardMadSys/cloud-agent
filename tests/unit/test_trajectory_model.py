"""Records, and the spans they add up to."""

from __future__ import annotations

import dataclasses
import json
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_shared.trajectory.facts import MAX_COUNT
from cloud_agent_shared.trajectory.records import (
    ATTEMPT,
    End,
    Grow,
    InvalidRecordError,
    Note,
    Open,
    Window,
    read_record,
    write_record,
)
from cloud_agent_shared.trajectory.spans import UNOPENED, Content, Span, apply, contents, fold

if TYPE_CHECKING:
    from cloud_agent_shared.trajectory.records import Record

EXAMPLES = sorted((Path(__file__).parents[1] / "fixtures" / "trajectory").glob("*.json"))
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


def _json(span: Span) -> dict[str, Any]:
    value = dataclasses.asdict(span)
    return {**value, "started_at": span.started_at and span.started_at.isoformat()}


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
def test_records_add_up_to_the_spans_of_each_example(path: Path) -> None:
    example = json.loads(path.read_text())
    records = list(enumerate(map(read_record, example["records"]), start=1))

    spans = fold(records)

    # Times compare as moments: the examples write them to the microsecond.
    expected = [
        {**span, "started_at": span["started_at"] and _same_moment(span["started_at"])}
        for span in example["spans"]
    ]
    assert [_json(span) for _, span in sorted(spans.items())] == expected
    said = {str(no): Content(**content) for no, content in example["contents"].items()}
    assert contents(records) == {
        span.no: said.get(str(span.no), Content()) for span in spans.values()
    }


def _as_any(value: object) -> Any:
    """``value`` for a parameter it does not fit, as one read at run time may not."""
    return value


def _same_moment(text: str) -> str:
    return datetime.fromisoformat(text).isoformat()


def test_there_are_examples() -> None:
    assert len(EXAMPLES) >= 7


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
def test_a_record_reads_back_as_it_was_written(path: Path) -> None:
    for value in json.loads(path.read_text())["records"]:
        record = read_record(value)
        assert read_record(json.loads(json.dumps(write_record(record)))) == record


@pytest.mark.parametrize(
    "record",
    [
        Open(no=3, kind="tool", at=NOON, input={}, facts={"exit_code": 0}),
        Open(no=3, kind="event", state="done", duration_ms=0, output=""),
        Open(no=-1, kind="event", name="sandbox_incident", state="done"),
        Grow(no=3, text=""),
        Note(no=0, window=Window(NOON, 0)),
        End(no=3, output=False),
    ],
)
def test_empty_and_zero_are_not_nothing(record: Any) -> None:
    assert read_record(write_record(record)) == record


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        {},
        {"record": "close", "no": 1},
        {"record": "open", "no": 1},
        {"record": "open", "no": 1, "kind": "attempt"},
        {"record": "open", "no": 0, "kind": "event"},
        {"record": "grow", "no": 0, "text": "x"},
        {"record": "end", "no": 0, "state": "failed"},
        {"record": "open", "no": -1, "kind": "event", "parent": 7},
        {"record": "open", "no": -9, "kind": "event", "agent": 7},
        {"record": "open", "no": 1, "kind": "tool", "agent": 0},
        {"record": "end", "no": 1, "at": "0001-01-01T00:00:00+01:00"},
        {"record": "end", "no": 1, "at": "9999-12-31T23:59:59.999999Z"},
        {"record": "note", "no": 1, "window": {"started_at": "1969-01-01Z", "duration_ms": 1}},
        {"record": ["open"], "no": 1, "kind": "tool"},
        {"record": "open", "no": 1, "kind": ["tool"]},
        {"record": "open", "no": 1, "kind": "tool", "extra": 1},
        {"record": "open", "no": 1, "kind": "tool", "parent": 1},
        {"record": "open", "no": 2, "kind": "tool", "agent": 3},
        {"record": "open", "no": 1, "kind": "tool", "output": "x"},
        {"record": "open", "no": 1, "kind": "tool", "at": "2026-12-29T12:00:00"},
        {"record": "open", "no": 1, "kind": "tool", "at": 5},
        {"record": "open", "no": 1, "kind": "tool", "facts": []},
        {"record": "open", "no": 1, "kind": "tool", "clock": "sundial"},
        {"record": "grow", "no": 1},
        {"record": "grow", "no": 1, "text": 5},
        {"record": "grow", "no": True, "text": ""},
        {"record": "note", "no": 1, "window": {"started_at": "2026-12-29T12:00:00Z"}},
        {"record": "note", "no": 1, "window": "long"},
        {"record": "end", "no": 1, "state": "open"},
        {"record": "end", "no": MAX_COUNT + 1},
    ],
)
def test_anything_else_is_no_record_and_the_error_does_not_repeat_it(value: Any) -> None:
    with pytest.raises(InvalidRecordError) as raised:
        read_record(value)
    assert "sundial" not in str(raised.value)


@pytest.mark.parametrize(
    "make",
    [
        lambda: Open(no=0, kind="event"),
        lambda: Note(no=2**31),
        lambda: Open(no=1, kind=_as_any("bogus")),
        lambda: Open(no=1, kind="tool", clock=_as_any("guess")),
        lambda: Open(no=1, kind="tool", state=_as_any("cancelled")),
        lambda: Open(no=3, kind="tool", parent=_as_any(1.5)),
        lambda: Open(no=1, kind="tool", input={1, 2}),
        lambda: Open(no=1, kind="tool", input=10**5000),
        lambda: End(no=1, state=_as_any("open")),
        lambda: Grow(no=1, text=_as_any(None)),
        lambda: Note(no=1, facts=_as_any(None)),
        lambda: Note(no=1, at=datetime(1970, 1, 1, tzinfo=timezone(timedelta(hours=1)))),
        lambda: Note(no=1, at=datetime(9998, 12, 31, 23, tzinfo=timezone(timedelta(hours=-5)))),
        lambda: Open(no=1, kind="attempt"),
        lambda: Open(no=2, kind="tool", parent=2),
        lambda: Open(no=2, kind="tool", agent=3),
        lambda: Open(no=-5, kind="event", parent=3),
        lambda: Open(no=1, kind="tool", output="x"),
        lambda: Open(no=1, kind="tool", state="done", duration_ms=-1),
        lambda: Open(no=1, kind="tool", at=NOON.replace(tzinfo=None)),
        lambda: Grow(no=0, text="x"),
        lambda: Note(no=1, window=Window(NOON, -1)),
        lambda: End(no=0),
    ],
)
def test_a_record_that_could_not_be_read_cannot_be_made(make: Any) -> None:
    with pytest.raises(InvalidRecordError):
        make()


def test_an_exit_code_can_name_a_signal() -> None:
    record = End(no=1, state="failed", facts={"exit_code": -9})
    assert read_record(write_record(record)) == record


def test_a_measurement_is_a_fact_in_the_form_it_came_in_unless_it_is_too_long() -> None:
    window = {"state": "final", "cpu": {"usec": 5, "said": "a\x00b"}}

    note = Note(no=ATTEMPT, facts={"member_window": window})
    long = Note(no=ATTEMPT, facts={"member_window": {"said": "x" * 5_000}})

    assert note.facts == {
        "member_window": {"state": "final", "cpu": {"usec": 5, "said": "a\ufffdb"}}
    }
    assert read_record(write_record(note)) == note
    assert long.facts == {}


def test_a_record_keeps_only_what_is_a_fact() -> None:
    values = {"exit_code": True, "cpu_usec": -1, "status": "", "calls": [1, "2"], "colour": "red"}
    record = read_record({"record": "note", "no": 1, "facts": {**values, "call_id": "x"}})
    assert record == Note(no=1, facts={"call_id": "x"})


def test_a_record_holds_only_what_postgres_can_store() -> None:
    value = {"record": "end", "no": 1, "output": ["a\x00b\ud800", float("nan"), float("inf")]}
    assert read_record(value) == End(no=1, output=["a\ufffdb\ufffd", None, None])


def test_a_record_is_what_is_read_back_of_it_whoever_made_it() -> None:
    deep: Any = "end"
    for _ in range(100):
        deep = [deep]
    values = {"model": "a\x00", "exit_code": -9, "colour": "red"}
    made: list[Record] = [
        Open(no=1, kind="tool", name="\ud800" * 2000, input=deep, facts=values),
        Open(no=2, kind="tool", name=""),
        Grow(no=1, text="a\x00"),
        Note(no=1, facts=values),
        End(no=1, output={"\x00": [float("inf"), 10**400], 1: ("a",)}, facts=values),
        Note(no=1, at=datetime(2026, 12, 29, 7, tzinfo=timezone(timedelta(hours=-5)))),
    ]
    assert [read_record(json.loads(json.dumps(write_record(record)))) for record in made] == made
    assert made[3] == Note(no=1, facts={"model": "a\ufffd", "exit_code": -9})


def test_a_time_is_read_as_utc() -> None:
    record = read_record({"record": "end", "no": 1, "at": "2026-12-29T07:00:00-05:00"})
    assert write_record(record)["at"] == "2026-12-29T12:00:00+00:00"


def test_a_note_can_come_before_the_attempt_or_a_span_is_known() -> None:
    assert apply(None, Note(no=0, facts={"cpu_usec": 1}), 1).kind == "attempt"
    assert apply(None, Note(no=4), 9) == Span(no=4, kind="event", name=UNOPENED, opened=9)


def test_a_long_text_adds_up_in_one_pass() -> None:
    pieces = [Grow(no=1, text="0123456789" * 4)] * 60_000
    started = time.monotonic()
    held = contents(enumerate([Open(no=1, kind="text"), *pieces], start=1))
    assert len(held[1].output) == 40 * 60_000
    # Joining at each piece took 18 seconds.
    assert time.monotonic() - started < 5


def test_a_later_note_counts_and_the_others_stay() -> None:
    span = apply(None, Open(no=1, kind="answer", facts={"input_tokens": 5, "model": "m"}), 1)
    span = apply(span, Note(no=1, facts={"input_tokens": 7}), 2)
    assert span.facts == {"input_tokens": 7, "model": "m"}

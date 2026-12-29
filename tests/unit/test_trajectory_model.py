"""Records, and the spans they add up to."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cloud_agent_shared.trajectory.facts import FACTS, MAX_COUNT, known_facts
from cloud_agent_shared.trajectory.records import (
    End,
    Grow,
    InvalidRecordError,
    Note,
    Open,
    Window,
    read_record,
    write_record,
)
from cloud_agent_shared.trajectory.spans import Span, apply, fold, outputs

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
    assert {str(no): output for no, output in outputs(records).items()} == example["outputs"]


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


def test_a_span_leaves_out_facts_it_cannot_hold() -> None:
    values = {"exit_code": True, "cpu_usec": -1, "status": "", "call_id": "x", "prefix": "y"}
    assert known_facts("tool", values) == {"call_id": "x"}


def test_a_later_note_counts_and_the_others_stay() -> None:
    span = apply(None, Open(no=1, kind="answer", facts={"input_tokens": 5, "model": "m"}), 1)
    span = apply(span, Note(no=1, facts={"input_tokens": 7}), 2)
    assert span.facts == {"input_tokens": 7, "model": "m"}


def test_an_exact_window_is_kept_when_the_end_comes_after_it() -> None:
    span = apply(None, Open(no=1, kind="tool", at=NOON), 1)
    span = apply(span, Note(no=1, window=Window(NOON, 30)), 2)
    span = apply(span, End(no=1, at=datetime(2026, 12, 29, 13, tzinfo=UTC)), 3)
    assert (span.state, span.duration_ms, span.clock) == ("done", 30, "exact")


def test_every_kind_has_facts_of_its_own() -> None:
    assert all(name.islower() for checks in FACTS.values() for name in checks)

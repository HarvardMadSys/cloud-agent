"""A turn's spans, and the one place that says what each record does to them.

The web app adds up a running turn's records by the same rules. ``tests/fixtures/trajectory`` holds
both to them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.trajectory.facts import READ_MS, Kind, known_facts
from cloud_agent_shared.trajectory.records import ATTEMPT, Clock, End, Grow, Note, Open, State

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime

    from cloud_agent_shared.trajectory.records import Record

#: The name of a span whose opening was lost: what is known of it are its later records.
UNOPENED: Final = "unopened"

_MILLISECOND: Final = timedelta(milliseconds=1)


@dataclass(frozen=True, slots=True, kw_only=True)
class Span:
    """One thing that happened in a turn. Its input and output are in the log, at its records."""

    no: int
    kind: Kind
    name: str | None = None
    parent: int = ATTEMPT
    agent: int | None = None
    state: State = "open"
    started_at: datetime | None = None
    duration_ms: int | None = None
    clock: Clock = "read"
    facts: Mapping[str, Any] = field(default_factory=dict)
    #: Where in the log the records stand that opened and ended it. Spans are in the order of the
    #: first, since clocks of two machines cannot order them.
    opened: int = 0
    ended: int | None = None


def fold(records: Iterable[tuple[int, Record]]) -> dict[int, Span]:
    """The spans, by number, that an attempt's records add up to, each with its place in the log."""
    spans = {ATTEMPT: Span(no=ATTEMPT, kind="attempt")}
    for position, record in records:
        spans[record.no] = apply(spans.get(record.no), record, position)
    return spans


def apply(span: Span | None, record: Record, position: int) -> Span:
    """``span`` after ``record``, which stands at ``position`` in the log.

    Every record gives a span, whatever came before it: what does not fit changes nothing, and
    stays in the log. The first opening and the first end count.
    """
    if isinstance(record, Open):
        return _opened(record, position) if span is None else span
    if span is None:
        span = Span(no=record.no, kind="event", name=UNOPENED, opened=position)
    if isinstance(record, Grow):
        return span
    if isinstance(record, Note):
        return _noted(span, record)
    return _ended(span, record, position) if span.state == "open" else span


def _opened(record: Open, position: int) -> Span:
    return Span(
        no=record.no,
        kind=record.kind,
        name=record.name,
        parent=record.parent,
        agent=record.agent,
        state=record.state,
        started_at=record.at,
        duration_ms=record.duration_ms,
        clock=record.clock,
        facts=known_facts(record.kind, record.facts),
        opened=position,
        ended=None if record.state == "open" else position,
    )


def _noted(span: Span, record: Note) -> Span:
    facts = {**span.facts, **known_facts(span.kind, record.facts)}
    if record.window is None:
        return replace(span, facts=facts)
    if span.clock != "exact" and span.duration_ms is not None:
        facts |= known_facts(span.kind, {READ_MS: span.duration_ms})
    return replace(
        span,
        started_at=record.window.started_at,
        duration_ms=record.window.duration_ms,
        clock="exact",
        facts=facts,
    )


def _ended(span: Span, record: End, position: int) -> Span:
    facts = {**span.facts, **known_facts(span.kind, record.facts)}
    ended = replace(span, state=record.state, facts=facts, ended=position)
    if span.clock == "exact" or span.started_at is None or record.at is None:
        return ended
    length = (record.at - span.started_at) // _MILLISECOND
    return replace(ended, duration_ms=length) if length >= 0 else ended


def outputs(records: Iterable[tuple[int, Record]]) -> dict[int, Any]:
    """What came out of each span that has an output: that of its end, or else the text it grew."""
    held: dict[int, Any] = {}
    over: set[int] = set()
    for _, record in records:
        if isinstance(record, Note) or record.no in over:
            continue
        if isinstance(record, Grow):
            held[record.no] = record.text if record.reset else held.get(record.no, "") + record.text
            continue
        if record.output is not None:
            held[record.no] = record.output
        if record.state != "open":
            over.add(record.no)
    return held

"""A turn's spans, and the one place that says what each record does to them.

The web app adds up a running turn's records by the same rules. ``tests/fixtures/trajectory`` holds
both to them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.trajectory.facts import READ_MS, Kind
from cloud_agent_shared.trajectory.records import ATTEMPT, Clock, End, Grow, Note, Open, State

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from cloud_agent_shared.trajectory.records import Record

#: The name of a span whose opening was lost: what is known of it are its later records.
UNOPENED: Final = "unopened"

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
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


@dataclass(frozen=True, slots=True, kw_only=True)
class Content:
    """What went into a span, what came out of it, and what else its records say, by name.

    These can be large, so a span itself has none of them.
    """

    input: Any = None
    #: Of an open span, the text it has grown so far.
    output: Any = None
    #: A later value counts, as it does for a fact.
    data: Mapping[str, Any] = field(default_factory=dict)


def fold(records: Iterable[tuple[int, Record]]) -> dict[int, Span]:
    """The spans, by number, that an attempt's records add up to, each with its place in the log."""
    spans = {ATTEMPT: _unopened(ATTEMPT, 0)}
    for position, record in records:
        if not isinstance(record, Grow):
            spans[record.no] = apply(spans.get(record.no), record, position)
    return spans


def apply(span: Span | None, record: Open | Note | End, position: int) -> Span:
    """``span`` after ``record``, which stands at ``position`` in the log.

    Every record gives a span, whatever came before it: what does not fit changes nothing, and
    stays in the log. The first opening and the first end count. A :class:`Grow` changes a span's
    text and nothing here.
    """
    if isinstance(record, Open):
        return _opened(record, position) if span is None else span
    if span is None:
        span = _unopened(record.no, position)
    if isinstance(record, Note):
        return _noted(span, record)
    return _ended(span, record, position) if span.state == "open" else span


def _unopened(no: int, position: int) -> Span:
    """A span known only from later records: the attempt, or one whose opening was lost."""
    if no == ATTEMPT:
        return Span(no=no, kind="attempt")
    return Span(no=no, kind="event", name=UNOPENED, opened=position)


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
        facts=record.facts,
        opened=position,
        ended=None if record.state == "open" else position,
    )


def _noted(span: Span, record: Note) -> Span:
    facts, window = {**span.facts, **record.facts}, record.window
    if window is None or span.state == "open" or (span.clock == "exact" != window.clock):
        return replace(span, facts=facts)
    if window.clock == "exact" != span.clock and span.duration_ms is not None:
        facts[READ_MS] = span.duration_ms
    return replace(
        span,
        started_at=window.started_at,
        duration_ms=window.duration_ms,
        clock=window.clock,
        facts=facts,
    )


def _ended(span: Span, record: End, position: int) -> Span:
    length = None
    if span.started_at is not None and record.at is not None:
        length = whole_ms(record.at) - whole_ms(span.started_at)
    return replace(
        span,
        state=record.state,
        duration_ms=length if length is not None and length >= 0 else None,
        # An exact start and an end that was only read do not make an exact length.
        clock="read" if span.clock == "exact" else span.clock,
        facts={**span.facts, **record.facts},
        ended=position,
    )


def whole_ms(moment: datetime) -> int:
    """``moment`` in whole milliseconds, all that a browser reads of a time.

    The length of a span is counted in them.
    """
    return (moment - _EPOCH) // _MILLISECOND


def contents(records: Iterable[tuple[int, Record]]) -> dict[int, Content]:
    """What each span that an attempt's records add up to has beside its times and facts.

    Its output is that of its end, or else the text it grew. A record that changes nothing of a
    span says nothing here either.
    """
    spans = {ATTEMPT: _unopened(ATTEMPT, 0)}
    held: dict[int, Content] = {ATTEMPT: Content()}
    pieces: dict[int, list[tuple[str, bool]]] = {}
    for position, record in records:
        no, span = record.no, spans.get(record.no)
        if isinstance(record, Grow):
            if span is not None and span.state == "open":
                pieces.setdefault(no, []).append((record.text, record.reset))
            continue
        spans[no] = apply(span, record, position)
        content = held.get(no, Content())
        if isinstance(record, Open):
            if span is None:
                held[no] = Content(input=record.input, output=record.output, data=record.data)
        elif isinstance(record, Note):
            held[no] = replace(content, data={**content.data, **record.data})
        elif span is None or span.state == "open":
            data = {**content.data, **record.data}
            held[no] = replace(content, output=record.output, data=data)
    for no, texts in pieces.items():
        if held[no].output is None:
            held[no] = replace(held[no], output=_grown(texts))
    return held


def _grown(pieces: Iterable[tuple[str, bool]]) -> str:
    """The text that a span's pieces add up to, each with whether it replaces those before it."""
    kept: list[str] = []
    for text, reset in pieces:
        if reset:
            kept.clear()
        kept.append(text)
    # Once, since joining at each piece copies a long text every time.
    return "".join(kept)

"""What an agent's events count, for tests without a database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from tests.support.trajectories import attempt, totals

from cloud_agent.domain.attempt_totals import TOKEN_COUNTS, TokenCounts, sum_tokens
from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.usage_sums import (
    USAGE_METRICS,
    AdminUsageAggregate,
    UsageSums,
    UsageUnknownRows,
)
from cloud_agent.ports.admin_queries import SummedUsage, UsageKey, UsageSelection
from cloud_agent.usage.admin_usage import merge_aggregates
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.records import ATTEMPT
from cloud_agent_shared.trajectory.spans import fold

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from cloud_agent_shared.trajectory.spans import Span

#: A minute in which test runs start and finish.
START = datetime(2026, 9, 9, 10, tzinfo=UTC)
END = START + timedelta(minutes=1)


class _Event(Protocol):
    """An event of a host's driver, or one that was reported."""

    @property
    def event_type(self) -> str: ...

    @property
    def payload(self) -> Mapping[str, Any]: ...


def reported_spans(runtime: str, events: Iterable[_Event]) -> dict[int, Span]:
    """The spans of an attempt whose agent sent ``events``."""
    reader = EventReader(runtime)
    for event in events:
        reader.read(ReportedEvent(event.event_type, dict(event.payload)))
    return fold(enumerate(reader.records, start=1))


def reported_tokens(runtime: str, events: Iterable[_Event]) -> TokenCounts:
    """The tokens of an attempt whose agent sent ``events``, as the database sums them.

    ``tests/integration/storage/test_reported_usage.py`` holds the two to each other.
    """
    spans = reported_spans(runtime, events)
    covered = spans[ATTEMPT].facts.get("counted_through", 0)
    counted = [
        {name: span.facts[name] for name in TOKEN_COUNTS if name in span.facts}
        for span in spans.values()
        if span.no == ATTEMPT or (span.kind == "answer" and span.no > covered)
    ]
    tokens = sum_tokens(attempt(totals=totals(**counts)) for counts in counted)
    if tokens.output_tokens == 0 and any(span.kind == "text" for span in spans.values()):
        tokens.output_tokens = None
    return tokens


def reported_requests(
    runtime: str, events: Iterable[_Event], *, of_subagents: bool = False
) -> list[int | None]:
    """The sizes of the model requests that ``events`` tell of, as the Context view lists them.

    ``tests/integration/storage/test_conversation_contexts.py`` says which answers are requests.
    """
    return [
        span.facts.get("prompt_tokens")
        for span in reported_spans(runtime, events).values()
        if span.kind == "answer" and (span.agent is not None) is of_subagents
        if "prompt_tokens" in span.facts or span.state == "done"
    ]


def reported_run(**tokens: int) -> AdminUsageAggregate:
    """The usage of one finished run whose agent told these metrics and no other."""
    return AdminUsageAggregate(
        run_count=1,
        totals=UsageSums(**dict.fromkeys(USAGE_METRICS) | tokens),
        unknown_rows=UsageUnknownRows(**{name: name not in tokens for name in USAGE_METRICS}),
        status_counts={"available": 1, "partial": 0, "pending": 0, "unavailable": 0},
    )


class FakeUsageSums:
    """``AdminUsageQueries.sums`` over groups that a test puts there."""

    def __init__(self) -> None:
        #: The runs by each key, the same runs whichever key it is.
        self.groups: dict[UsageKey, dict[str | None, AdminUsageAggregate]] = {}
        self.error: Exception | None = None
        #: What every call asked for: the selection, the keys and the size of a bucket.
        self.asked: list[tuple[UsageSelection, tuple[UsageKey, ...], str]] = []

    async def sums(
        self, selection: UsageSelection, *, by: Sequence[UsageKey], bucket: str = "day"
    ) -> SummedUsage:
        self.asked.append((selection, tuple(by), bucket))
        if self.error is not None:
            raise self.error
        groups = {key: self.groups.get(key, {}) for key in by}
        total = merge_aggregates(list(next(filter(None, groups.values()), {}).values()))
        return SummedUsage(total=total, by=groups)

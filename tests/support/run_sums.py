"""Usage sums for tests: one reduction of every run, and what a store hands out for it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.usage.admin_usage import (
    AdminUsageAggregate,
    AdminUsageBreakdown,
    AdminUsageDay,
    DayBucket,
    Prepared,
    day_key,
    days_breakdown,
    grouped_aggregates,
    merge_aggregates,
    prepare_jobs,
    ranked_breakdown,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


def aggregate_prepared(prepared: list[Prepared]) -> AdminUsageAggregate:
    """All the runs, added up."""
    return merge_aggregates([usage for _, usage in prepared])


def breakdown(
    prepared: list[Prepared], *, dimension: Literal["user_id", "model"]
) -> AdminUsageBreakdown:
    """The runs grouped by one stored field; a missing or empty key is one unknown group."""
    return ranked_breakdown(grouped_aggregates(prepared, lambda row: row.get(dimension) or None))


def days_of(prepared: list[Prepared], *, buckets: list[DayBucket]) -> list[AdminUsageDay]:
    """The runs of each UTC creation day."""
    return days_breakdown(
        grouped_aggregates(prepared, lambda row: day_key(row["created_at"])), buckets=buckets
    )


def summed_rows(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``jobs``, each with its attempts under ``usage``, as the database sums them."""
    prepared = prepare_jobs(jobs, terminal_states=TERMINAL_STATES)
    levels = {
        "all": lambda _row: None,
        "user_id": lambda row: row["user_id"] or None,
        "model": lambda row: row["model"] or None,
        "day": lambda row: day_key(row["created_at"]),
    }
    return [
        {"level": level, "key": key, **usage.model_dump()}
        for level, by in levels.items()
        for key, usage in grouped_aggregates(prepared, by).items()
    ]


def run_parts(
    summed: list[dict[str, Any]], unsummed: list[dict[str, Any]], *, max_runs: int
) -> Iterator[tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]]:
    """The parts of ``AdminUsageQueries.run_sums``: ``summed``, then ``unsummed`` in batches."""
    yield summed_rows(summed), [], []
    for offset in range(0, len(unsummed), max_runs):
        batch = unsummed[offset : offset + max_runs]
        yield (
            [],
            [{key: value for key, value in job.items() if key != "usage"} for job in batch],
            [row for job in batch for row in job["usage"]],
        )

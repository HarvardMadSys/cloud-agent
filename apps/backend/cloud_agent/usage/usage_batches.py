"""Sum model usage over any range: one owner's in bounded batches, or every owner's.

A range over the run and attempt budgets of one batch is read in several from one
snapshot, each reduced and merged before the next is read, so memory stays bounded
and the result equals that of one unbounded read. Every owner's runs are summed by the
database, and only those whose stored usage is not current are read in such batches. A
read that needs more than one batch waits for one of :data:`MULTI_BATCH_SLOTS`, and every
read stops at :data:`OWNER_USAGE_DEADLINE_S` with an error, never a partial sum.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.ports.admin_queries import UsageQueryUnavailable
from cloud_agent.usage.admin_usage import (
    MAX_USAGE_ATTEMPTS,
    MAX_USAGE_RUNS,
    UNKNOWN_MODEL_GROUP,
    AdminUsageAggregate,
    AdminUsageBreakdown,
    AdminUsageDay,
    day_key,
    grouped_aggregates,
    merge_aggregates,
    prepare_jobs,
    ranked_breakdown,
)
from cloud_agent.usage.usage_range import BucketSize, bucket_key, buckets

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from datetime import datetime

    from cloud_agent.ports.admin_queries import AdminUsageQueries

#: The longest one batched usage read may take, all batches included.
OWNER_USAGE_DEADLINE_S = 60.0
#: Reads of more turns than one full batch holds, running at once in this process.
MULTI_BATCH_SLOTS = 2
_SLOTS = asyncio.Semaphore(MULTI_BATCH_SLOTS)


@dataclass
class WindowUsage:
    """Every matching run of a window, summed once in all and once in each way."""

    summary: AdminUsageAggregate
    #: Keyed by the UTC creation day; a day without runs is absent.
    by_day: dict[str, AdminUsageAggregate]
    by_user: dict[str | None, AdminUsageAggregate]
    by_model: dict[str | None, AdminUsageAggregate]
    #: Batches of runs reduced here, because the database could not sum them.
    batches: int = 0


@dataclass
class BatchedUsage:
    """The owner's usage over a range, every run counted exactly once."""

    summary: AdminUsageAggregate
    buckets: list[AdminUsageDay]
    by_model: AdminUsageBreakdown
    by_thread: dict[str, AdminUsageAggregate] = field(default_factory=dict)
    batches: int = 0


class _Merger:
    """Running aggregates per key, merged after every batch."""

    def __init__(self) -> None:
        self.values: dict[Any, AdminUsageAggregate] = {}

    def add(self, parts: dict[Any, AdminUsageAggregate]) -> None:
        for key, part in parts.items():
            known = self.values.get(key)
            self.values[key] = part if known is None else merge_aggregates([known, part])


def _prepared(cohort: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[Any]:
    """One batch's runs, each with its attempts' usage resolved (CPU-bound)."""
    usage_by_job: dict[str, list[dict[str, Any]]] = {row["id"]: [] for row in cohort}
    for row in rows:
        usage_by_job[row["job_id"]].append(row)
    jobs = [{**row, "usage": usage_by_job[row["id"]]} for row in cohort]
    return prepare_jobs(jobs, terminal_states=TERMINAL_STATES)


def _reduce(
    cohort: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    size: BucketSize,
    by_thread: bool,
) -> tuple[dict[Any, AdminUsageAggregate], ...]:
    """One batch's summary, bucket, model and thread aggregates (CPU-bound)."""
    prepared = _prepared(cohort, rows)
    summary = grouped_aggregates(prepared, lambda _row: None)
    per_bucket = grouped_aggregates(prepared, lambda row: bucket_key(row["created_at"], size))
    per_model = grouped_aggregates(prepared, lambda row: row.get("model") or UNKNOWN_MODEL_GROUP)
    per_thread = grouped_aggregates(prepared, lambda row: row["thread_id"]) if by_thread else {}
    return summary, per_bucket, per_model, per_thread


#: How a run's key at each level of :meth:`AdminUsageQueries.run_sums` is read from its row.
_LEVELS: dict[str, Callable[[dict[str, Any]], str | None]] = {
    "all": lambda _row: None,
    "user_id": lambda row: row.get("user_id") or UNKNOWN_MODEL_GROUP,
    "model": lambda row: row.get("model") or UNKNOWN_MODEL_GROUP,
    "day": lambda row: day_key(row["created_at"]),
}


def _reduce_levels(
    cohort: list[dict[str, Any]], rows: list[dict[str, Any]]
) -> dict[tuple[str, str | None], AdminUsageAggregate]:
    """One batch's aggregates by level and key (CPU-bound)."""
    prepared = _prepared(cohort, rows)
    return {
        (level, name): usage
        for level, key in _LEVELS.items()
        for name, usage in grouped_aggregates(prepared, key).items()
    }


def _summed_levels(
    sums: list[dict[str, Any]],
) -> dict[tuple[str, str | None], AdminUsageAggregate]:
    """The database's rows as aggregates, keyed as :func:`_reduce_levels` keys them."""
    return {
        (row["level"], row["key"]): AdminUsageAggregate.model_validate(
            {name: value for name, value in row.items() if name not in ("level", "key")}
        )
        for row in sums
    }


def _empty() -> AdminUsageAggregate:
    return AdminUsageAggregate(run_count=0)


@contextlib.asynccontextmanager
async def _slot(deadline: float) -> AsyncIterator[None]:
    remaining = deadline - time.monotonic()
    try:
        await asyncio.wait_for(_SLOTS.acquire(), timeout=max(0.0, remaining))
    except TimeoutError:
        raise UsageQueryUnavailable from None
    try:
        yield
    finally:
        _SLOTS.release()


async def _reduced_batches(
    queries: AdminUsageQueries,
    reduce: Callable[[list[dict[str, Any]], list[dict[str, Any]]], tuple[Any, ...]],
    *,
    since: datetime,
    until: datetime,
    user_id: str,
    thread_ids: list[str] | None,
    max_runs: int,
    deadline_s: float,
) -> AsyncIterator[tuple[Any, ...]]:
    """Each bounded batch of an owner's selection, reduced on a worker thread."""
    deadline = time.monotonic() + deadline_s
    batches = 0
    async with contextlib.AsyncExitStack() as slot:
        async for cohort, rows in queries.batched_selection(
            since=since,
            until=until,
            user_id=user_id,
            thread_ids=thread_ids,
            max_runs=max_runs,
            max_attempts=MAX_USAGE_ATTEMPTS,
            deadline=deadline,
        ):
            if batches == 1:
                await slot.enter_async_context(_slot(deadline))
            batches += 1
            yield await asyncio.to_thread(reduce, cohort, rows)


async def owner_usage(
    queries: AdminUsageQueries,
    *,
    user_id: str,
    since: datetime,
    until: datetime,
    size: BucketSize,
    thread_ids: list[str] | None = None,
    max_runs: int = MAX_USAGE_RUNS,
    deadline_s: float = OWNER_USAGE_DEADLINE_S,
) -> BatchedUsage:
    """The owner's usage of runs created in ``[since, until)``, bucketed by ``size``.

    With ``thread_ids``, only those conversations', and an aggregate for each.

    Raises:
        UsageQueryTooLarge: If one minimal batch exceeds a budget.

        UsageQueryUnavailable: If a statement fails or the deadline passes.
    """
    summary, per_bucket, per_model, per_thread = _Merger(), _Merger(), _Merger(), _Merger()
    batches = 0
    async for parts in _reduced_batches(
        queries,
        functools.partial(_reduce, size=size, by_thread=thread_ids is not None),
        since=since,
        until=until,
        user_id=user_id,
        thread_ids=thread_ids,
        max_runs=max_runs,
        deadline_s=deadline_s,
    ):
        batches += 1
        for merger, part in zip((summary, per_bucket, per_model, per_thread), parts, strict=True):
            merger.add(part)
    return BatchedUsage(
        summary=summary.values.get(None) or _empty(),
        buckets=[
            AdminUsageDay(
                date=bucket_key(start, size),
                since=start,
                until=end,
                usage=per_bucket.values.get(bucket_key(start, size)) or _empty(),
            )
            for start, end in buckets(since, until, size)
        ],
        by_model=ranked_breakdown(per_model.values),
        by_thread=per_thread.values,
        batches=batches,
    )


async def window_usage(
    queries: AdminUsageQueries,
    *,
    since: datetime,
    until: datetime,
    user_id: str | None = None,
    model: str | None = None,
    runtime: str | None = None,
    repo: str | None = None,
    max_runs: int = MAX_USAGE_RUNS,
    deadline_s: float = OWNER_USAGE_DEADLINE_S,
) -> WindowUsage:
    """The runs created in ``[since, until)`` that match every filter given, of every owner.

    Raises:
        UsageQueryTooLarge: If one minimal batch exceeds a budget.

        UsageQueryUnavailable: If a statement fails or the deadline passes.
    """
    levels = _Merger()
    deadline = time.monotonic() + deadline_s
    batches = turns = 0
    async with (
        # Closed at once when the slot or the deadline ends the read: it holds a connection.
        contextlib.aclosing(
            queries.run_sums(
                since=since,
                until=until,
                user_id=user_id,
                model=model,
                runtime=runtime,
                repo=repo,
                max_runs=max_runs,
                max_attempts=MAX_USAGE_ATTEMPTS,
                deadline=deadline,
            )
        ) as parts,
        contextlib.AsyncExitStack() as slot,
    ):
        async for sums, cohort, rows in parts:
            levels.add(await asyncio.to_thread(_summed_levels, sums))
            if not cohort:
                continue
            # By its turns and not its batches, which may be much smaller than ``max_runs``.
            if turns <= max_runs < turns + len(cohort):
                await slot.enter_async_context(_slot(deadline))
            turns += len(cohort)
            batches += 1
            levels.add(await asyncio.to_thread(_reduce_levels, cohort, rows))
    keyed: dict[str, dict[Any, AdminUsageAggregate]] = {level: {} for level in _LEVELS}
    for (level, key), usage in levels.values.items():
        keyed[level][key] = usage
    return WindowUsage(
        summary=keyed["all"].get(None) or _empty(),
        by_day=keyed["day"],
        by_user=keyed["user_id"],
        by_model=keyed["model"],
        batches=batches,
    )

"""Sum model usage over any range in bounded batches: one owner's, or every owner's.

The admin Usage aggregation refuses a selection over its run and attempt
budgets, which protected the database by making long ranges impossible. An
owner's ``all`` range must cover everything they have, and the admin
Overview's top token users must cover a busy week, so both are read in
batches instead (:meth:`AdminUsageQueries.batched_selection`): each batch is
held to the same budgets, all of them come from one snapshot, and each is
reduced and merged before the next is read, so memory stays bounded by one
batch. The merge is exact (:func:`cloud_agent.usage.admin_usage.merge_aggregates`):
the result is the aggregate a single unbounded selection would have returned.

Two more bounds protect the service: a read that needs more than one batch
waits for one of :data:`MULTI_BATCH_SLOTS`, and every read stops at
:data:`OWNER_USAGE_DEADLINE_S` with an error rather than a partial sum.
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
#: Multi-batch reads running at once in this process. A read that fits one
#: batch never waits for a slot.
MULTI_BATCH_SLOTS = 2
_SLOTS = asyncio.Semaphore(MULTI_BATCH_SLOTS)


@dataclass
class TopUsers:
    """Every owner's runs in a window, summed, and the owners ranked by reported tokens."""

    summary: AdminUsageAggregate
    by_user: AdminUsageBreakdown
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


def _reduce_by_user(
    cohort: list[dict[str, Any]], rows: list[dict[str, Any]]
) -> tuple[dict[Any, AdminUsageAggregate], ...]:
    """One batch's summary and per-owner aggregates (CPU-bound)."""
    prepared = _prepared(cohort, rows)
    # Keyed as the Usage page's ``by_user`` breakdown keys its groups.
    return (
        grouped_aggregates(prepared, lambda _row: None),
        grouped_aggregates(prepared, lambda row: row.get("user_id") or UNKNOWN_MODEL_GROUP),
    )


def _empty() -> AdminUsageAggregate:
    return AdminUsageAggregate(run_count=0, attempt_count=0)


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
    user_id: str | None,
    thread_ids: list[str] | None,
    max_runs: int,
    deadline_s: float,
) -> AsyncIterator[tuple[Any, ...]]:
    """Each bounded batch of a selection, reduced on a worker thread.

    A read that needs a second batch waits for a slot first, and the whole
    read stops at the deadline.
    """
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
                # A second batch makes this a long read: it now shares a slot.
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

    Pass ``thread_ids`` to sum only those conversations, with a per-thread
    aggregate for each.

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


async def top_users(
    queries: AdminUsageQueries,
    *,
    since: datetime,
    until: datetime,
    top: int,
    max_runs: int = MAX_USAGE_RUNS,
    deadline_s: float = OWNER_USAGE_DEADLINE_S,
) -> TopUsers:
    """Every owner's runs created in ``[since, until)``, and the ``top`` owners by tokens.

    The numbers are the Usage page's for the same window: the summary its
    ``summary``, and the groups the first ``top`` of its ``by_user``. A window
    with more runs than one Usage read takes is summed batch by batch, never
    refused for its size.

    Raises:
        UsageQueryTooLarge: If one minimal batch exceeds a budget.
        UsageQueryUnavailable: If a statement fails or the deadline passes.
    """
    summary, per_user = _Merger(), _Merger()
    batches = 0
    async for parts in _reduced_batches(
        queries,
        _reduce_by_user,
        since=since,
        until=until,
        user_id=None,
        thread_ids=None,
        max_runs=max_runs,
        deadline_s=deadline_s,
    ):
        batches += 1
        for merger, part in zip((summary, per_user), parts, strict=True):
            merger.add(part)
    return TopUsers(
        summary=summary.values.get(None) or _empty(),
        by_user=ranked_breakdown(per_user.values, top=top),
        batches=batches,
    )

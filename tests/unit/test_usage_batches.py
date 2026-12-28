"""Batched usage, one owner's or every owner's, equals the single unbounded aggregate, exactly."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from tests.support.run_sums import aggregate_prepared, breakdown, days_of, run_parts
from tests.support.usage import attempt_row

from cloud_agent.ports.admin_queries import UsageQueryUnavailable
from cloud_agent.usage import usage_batches
from cloud_agent.usage.admin_usage import (
    day_buckets,
    days_breakdown,
    merge_aggregates,
    prepare_jobs,
    ranked_breakdown,
)
from cloud_agent.usage.usage_batches import owner_usage, window_usage
from cloud_agent.usage.usage_range import (
    bucket_key,
    bucket_size,
    buckets,
    resolve_range,
)

TERMINAL = ("succeeded", "failed", "cancelled")
START = datetime(2025, 1, 1, tzinfo=UTC)


def _attempt(job_id: str, index: int) -> dict:
    """One attempt's rollup, as the agent reported it."""
    report = {
        "input_tokens": 20 + index,
        "output_tokens": 10 + index,
        "cache_read_tokens": 80,
        "cache_write_tokens": 0,
        # An unreported counter stays unknown and is counted, never summed as 0.
        "reasoning_output_tokens": None if index % 7 == 0 else index,
    }
    return attempt_row(job_id, index, report)


def _jobs(count: int) -> list[dict]:
    jobs = []
    for index in range(count):
        job_id = f"ajob_{index:05d}"
        # Every eleventh turn reported nothing: unavailable, never zero.
        usage = [] if index % 11 == 0 else [_attempt(job_id, index)]
        jobs.append(
            {
                "id": job_id,
                "user_id": "owner",
                "thread_id": f"athr_{index % 5}",
                "model": f"model-{index % 3}",
                "runtime": "claude-code",
                "repo": "r",
                "state": "succeeded",
                "created_at": START + timedelta(hours=7 * index),
                "usage": usage,
            }
        )
    return jobs


class _Queries:
    """Partitions the jobs into batches the way the keyset read does."""

    def __init__(self, jobs: list[dict]) -> None:
        self.jobs = jobs
        self.batch_sizes: list[int] = []
        #: The jobs the database cannot sum, by id.
        self.stale: set[str] = set()
        #: The most jobs in one part of the sums, when it is fewer than the reader allows.
        self.part_size = 10_000

    async def batched_selection(
        self, *, since, until, user_id, thread_ids, max_runs, deadline, **_
    ):
        selected = [
            job
            for job in self.jobs
            if since <= job["created_at"] < until
            and job["user_id"] == user_id
            and (thread_ids is None or job["thread_id"] in thread_ids)
        ]
        for offset in range(0, len(selected), max_runs):
            if time.monotonic() > deadline:
                raise UsageQueryUnavailable
            batch = selected[offset : offset + max_runs]
            self.batch_sizes.append(len(batch))
            cohort = [{k: v for k, v in job.items() if k != "usage"} for job in batch]
            rows = [row for job in batch for row in job["usage"]]
            yield cohort, rows

    async def run_sums(self, *, since, until, max_runs, deadline, **_):
        if time.monotonic() > deadline:
            raise UsageQueryUnavailable
        selected = [job for job in self.jobs if since <= job["created_at"] < until]
        stale = [job for job in selected if job["id"] in self.stale]
        current = [job for job in selected if job["id"] not in self.stale]
        for part in run_parts(current, stale, max_runs=min(max_runs, self.part_size)):
            if part[1]:
                self.batch_sizes.append(len(part[1]))
            yield part


async def test_many_small_batches_sum_to_the_single_aggregate():
    jobs = _jobs(230)
    until = START + timedelta(days=200)
    queries = _Queries(jobs)
    usage = await owner_usage(
        queries, user_id="owner", since=START, until=until, size="week", max_runs=17
    )
    assert usage.batches == len(queries.batch_sizes) > 10
    single = aggregate_prepared(prepare_jobs(jobs, terminal_states=TERMINAL))
    assert usage.summary.model_dump() == single.model_dump()
    assert usage.summary.totals is not None
    assert usage.summary.unknown_rows is not None and usage.summary.unknown_rows.reasoning > 0
    # Buckets partition the runs; empty buckets are present, not skipped.
    assert sum(bucket.usage.run_count for bucket in usage.buckets) == 230
    assert [b.date for b in usage.buckets] == [
        bucket_key(start, "week") for start, _ in buckets(START, until, "week")
    ]
    reference = breakdown(prepare_jobs(jobs, terminal_states=TERMINAL), dimension="model")
    assert usage.by_model.model_dump() == reference.model_dump()


async def test_thread_selection_sums_each_conversation():
    jobs = _jobs(60)
    usage = await owner_usage(
        _Queries(jobs),
        user_id="owner",
        since=START,
        until=START + timedelta(days=60),
        size="day",
        thread_ids=["athr_1", "athr_2"],
        max_runs=9,
    )
    assert set(usage.by_thread) == {"athr_1", "athr_2"}
    for thread, aggregate in usage.by_thread.items():
        expected = aggregate_prepared(
            prepare_jobs([j for j in jobs if j["thread_id"] == thread], terminal_states=TERMINAL)
        )
        assert aggregate.model_dump() == expected.model_dump()


@pytest.mark.parametrize(
    ("stale", "batches"),
    [("none", 0), ("a third", 5), ("every one", 14)],
)
async def test_a_window_is_summed_as_one_reduction_of_every_run(stale: str, batches: int):
    """Whichever runs the database could not sum, the answer is the one reduction's."""
    jobs = _jobs(230)
    # Eight owners, each with a different share of the turns.
    for index, job in enumerate(jobs):
        job["user_id"] = f"owner-{index % 8}" if index % 3 else f"owner-{index % 2}"
        # One still running that reported nothing yet, and one whose agent did.
        job["state"] = "running" if index in (22, 23) else "succeeded"
    queries = _Queries(jobs)
    step = {"none": 0, "a third": 3, "every one": 1}[stale]
    queries.stale = {job["id"] for job in jobs[::step]} if step else set()
    until = START + timedelta(days=200)

    usage = await window_usage(queries, since=START, until=until, max_runs=17)

    assert usage.batches == len(queries.batch_sizes) == batches
    prepared = prepare_jobs(jobs, terminal_states=TERMINAL)
    assert usage.summary == aggregate_prepared(prepared)
    assert ranked_breakdown(usage.by_user) == breakdown(prepared, dimension="user_id")
    assert ranked_breakdown(usage.by_model) == breakdown(prepared, dimension="model")
    assert len(usage.by_user) == 8 and len(usage.by_model) == 3
    days = day_buckets(since=START, until=until)
    assert days_breakdown(usage.by_day, buckets=days) == days_of(prepared, buckets=days)


@pytest.mark.parametrize("part_size", [2, 5])
async def test_a_window_waits_for_a_slot_only_with_more_than_one_batch(monkeypatch, part_size):
    """What the database sums, and one batch beside it, never queue behind other long reads.

    One batch is as many turns as the reader allows, in however many parts they come.
    """
    monkeypatch.setattr(usage_batches, "_SLOTS", asyncio.Semaphore(0))
    jobs = _jobs(20)
    queries = _Queries(jobs)
    queries.part_size = part_size
    window = {"since": START, "until": START + timedelta(days=60), "max_runs": 5}
    for stale in (0, 5):
        queries.stale = {job["id"] for job in jobs[:stale]}
        usage = await window_usage(queries, **window, deadline_s=5)
        assert usage.summary.run_count == 20
    queries.stale = {job["id"] for job in jobs[:6]}
    with pytest.raises(UsageQueryUnavailable):
        await window_usage(queries, **window, deadline_s=0.05)


async def test_the_deadline_refuses_rather_than_returning_part():
    with pytest.raises(UsageQueryUnavailable):
        await owner_usage(
            _Queries(_jobs(50)),
            user_id="owner",
            since=START,
            until=START + timedelta(days=60),
            size="day",
            max_runs=5,
            deadline_s=-1,
        )


def test_merging_nothing_is_an_empty_aggregate_with_unknown_totals():
    merged = merge_aggregates([])
    assert merged.run_count == 0 and merged.totals is None


def test_presets_and_buckets():
    now = datetime(2026, 10, 29, 15, 4, tzinfo=UTC)
    today = resolve_range("today", first_record_at=None, now=now)
    assert today.since == datetime(2026, 10, 29, tzinfo=UTC) and today.until == now
    week = resolve_range("7d", first_record_at=None, now=now)
    assert week.since == datetime(2026, 10, 23, tzinfo=UTC)
    month = resolve_range("30d", first_record_at=None, now=now)
    assert len(buckets(month.since, month.until, month.bucket)) == 30
    long_ago = datetime(2019, 2, 3, 4, 5, tzinfo=UTC)
    every = resolve_range("all", first_record_at=long_ago, now=now)
    assert every.since == datetime(2019, 2, 3, tzinfo=UTC) and every.bucket == "month"
    spans = buckets(every.since, every.until, every.bucket)
    assert spans[0][0] == every.since and spans[-1][1] == now
    assert all(a[1] == b[0] for a, b in pairwise(spans))
    assert bucket_size(now - timedelta(days=91), now) == "day"
    assert bucket_size(now - timedelta(days=200), now) == "week"
    # A future first record (clock skew) never starts the range after today.
    assert (
        resolve_range("all", first_record_at=now + timedelta(days=2), now=now).since == today.since
    )

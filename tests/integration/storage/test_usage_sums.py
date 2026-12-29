"""Usage summed over the turns of a range: which turns count, by what, and what is missing."""

from __future__ import annotations

import random
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.attempt_ledger import seed_attempt

from cloud_agent.ports.admin_queries import UsageQueryUnavailable, UsageSelection
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent.storage.repositories.admin import usage as usage_sql
from cloud_agent.usage.admin_usage import AdminUsageAggregate
from cloud_agent.usage.sums import USAGE_METRICS
from cloud_agent_shared.trajectory.records import Open

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NOON = datetime(2026, 9, 9, 12, tzinfo=UTC)
DAY = timedelta(days=1)
ALL = UsageSelection(since=NOON - 40 * DAY, until=NOON + 40 * DAY)
#: The counts that all runtimes tell but one or two.
TOLD = {"prompt_tokens": 100, "output_tokens": 10, "cache_read_tokens": 80}


async def _turn(
    pool,
    store: Storage,
    *reports: dict[str, int] | None,
    at: datetime = NOON,
    state: str = "succeeded",
    **job: Any,
) -> dict[str, Any]:
    """A turn made at ``at``, with an attempt for each of ``reports``; None reported nothing."""
    turn = await create_job(store, **{"user_id": "ann"} | job)
    for no, tokens in enumerate(reports, start=1):
        over = None if state == "running" and no == len(reports) else at
        _, attempt_id = await seed_attempt(
            pool, store, job=turn, attempt_no=no, started_at=at, finished_at=over
        )
        if tokens is not None:
            async with pool.acquire() as conn, conn.transaction():
                answer = Open(no=1, kind="answer", state="done", at=at, facts=tokens)
                await append_records(conn, attempt_id, [answer])
    await pool.execute(
        "UPDATE agent_jobs SET created_at = $2, state = $3, native_turn_no = turn_no WHERE id = $1",
        turn["id"],
        at,
        state,
    )
    return turn


def _tokens(usage: AdminUsageAggregate) -> dict[str, int | None] | None:
    return None if usage.totals is None else usage.totals.model_dump()


def _known(**known: int) -> dict[str, int | None]:
    return dict.fromkeys(USAGE_METRICS) | known


async def test_every_attempt_of_a_turn_counts_and_each_turn_once(
    job_pool, job_store: Storage
) -> None:
    await _turn(job_pool, job_store, TOLD, TOLD)
    await _turn(job_pool, job_store, TOLD, state="running")
    usage = (await job_store.admin_usage.sums(ALL, by=("model",))).total
    assert _tokens(usage) == _known(tokens_in=300, tokens_out=30, cache_read=240)
    assert (usage.run_count, usage.active_runs) == (2, 1)
    assert usage.unknown_rows is not None
    assert usage.unknown_rows.model_dump() == {
        "tokens_in": 0,
        "tokens_out": 0,
        "cache_read": 0,
        "cache_write": 3,
        "reasoning": 3,
    }


async def test_what_was_not_reported_is_missing_and_never_zero(
    job_pool, job_store: Storage
) -> None:
    await _turn(job_pool, job_store, TOLD, None, model="partly")
    await _turn(job_pool, job_store, None, model="silent")
    await _turn(job_pool, job_store, model="never ran", state="failed")
    await _turn(job_pool, job_store, None, model="running", state="running")
    await _turn(job_pool, job_store, model="queued", state="queued")
    await _turn(job_pool, job_store, TOLD, None, model="retried", state="running")
    await _turn(job_pool, job_store, {"output_tokens": 0}, model="zero")

    usage = await job_store.admin_usage.sums(ALL, by=("model",))

    status = {
        model: next(name for name, turns in each.status_counts.items() if turns)
        for model, each in usage.by["model"].items()
    }
    assert status == {
        "partly": "partial",
        "silent": "unavailable",
        "never ran": "unavailable",
        "running": "pending",
        "queued": "pending",
        "retried": "available",
        "zero": "available",
    }
    assert usage.total.status_counts == {
        "available": 2,
        "partial": 1,
        "pending": 2,
        "unavailable": 2,
    }
    assert _tokens(usage.by["model"]["silent"]) is None
    assert usage.by["model"]["silent"].unknown_rows is None
    assert _tokens(usage.by["model"]["zero"]) == _known(tokens_out=0)


async def test_an_empty_range_has_no_turns_and_no_totals(job_store: Storage) -> None:
    usage = await job_store.admin_usage.sums(ALL, by=("model", "bucket"))
    assert usage.total == AdminUsageAggregate(run_count=0)
    assert usage.by == {"model": {}, "bucket": {}}


@pytest.mark.parametrize(
    ("narrowed", "found"),
    [
        ({}, {"one", "two", "three"}),
        ({"since": NOON}, {"two", "three"}),
        ({"until": NOON}, {"one"}),
        ({"user_id": "ann"}, {"one", "two"}),
        ({"model": "two"}, {"two"}),
        ({"runtime": "pi"}, {"three"}),
        ({"repo": "owner/three"}, {"three"}),
        ({"user_id": "ann", "model": "three"}, set()),
        ({"thread_ids": []}, set()),
    ],
)
async def test_a_turn_counts_if_it_matches_every_filter(
    job_pool, job_store: Storage, narrowed, found
) -> None:
    await _turn(job_pool, job_store, TOLD, model="one", at=NOON - timedelta(microseconds=1))
    await _turn(job_pool, job_store, TOLD, model="two")
    await _turn(
        job_pool,
        job_store,
        TOLD,
        model="three",
        user_id="ben",
        runtime="pi",
        repo="owner/three",
    )
    everything = {"since": ALL.since, "until": ALL.until}
    selection = UsageSelection(**everything | narrowed)
    usage = await job_store.admin_usage.sums(selection, by=("model",))
    assert usage.by["model"].keys() == found
    assert usage.total.run_count == len(found)


async def test_a_conversations_usage_is_that_of_its_own_turns(job_pool, job_store: Storage) -> None:
    first, second, _ = [await _turn(job_pool, job_store, TOLD) for _ in range(3)]
    await job_pool.execute(
        "UPDATE agent_jobs SET fork_source_job_id = $1 WHERE id = $2", first["id"], second["id"]
    )
    asked = [first["thread_id"], second["thread_id"]]
    usage = await job_store.admin_usage.sums(
        UsageSelection(since=ALL.since, until=ALL.until, thread_ids=asked), by=("thread_id",)
    )
    # A Fork's copied turn ran, and counts, where it was copied from.
    assert usage.by["thread_id"].keys() == {first["thread_id"]}


@pytest.mark.parametrize(
    ("bucket", "names"),
    [
        ("day", {"2026-08-31", "2026-09-06", "2026-09-07", "2026-09-30"}),
        ("week", {"2026-08-31", "2026-09-07", "2026-09-28"}),
        ("month", {"2026-08-01", "2026-09-01"}),
    ],
)
async def test_a_bucket_is_one_of_utc_whatever_the_databases_time_zone(
    job_pool, job_store: Storage, bucket, names
) -> None:
    for month, day, hour in ((8, 31, 0), (9, 6, 23), (9, 7, 0), (9, 30, 23)):
        await _turn(job_pool, job_store, TOLD, at=datetime(2026, month, day, hour, 59, tzinfo=UTC))
    database = await job_pool.fetchval("SELECT current_database()")
    for zone in ("Pacific/Kiritimati", "America/New_York", "UTC"):
        await job_pool.execute(f'ALTER DATABASE "{database}" SET timezone = "{zone}"')
        await job_pool.expire_connections()
        usage = await job_store.admin_usage.sums(ALL, by=("bucket",), bucket=bucket)
        assert usage.by["bucket"].keys() == names


async def test_each_grouping_adds_up_to_the_total(job_pool, job_store: Storage) -> None:
    """Against sums made one turn at a time, over turns with every kind of gap."""
    chance = random.Random(20260909)
    turns = []
    for _ in range(80):
        reports = [
            chance.choice(
                [
                    None,
                    {
                        name: chance.randrange(100)
                        for name in (*TOLD, "cache_write_tokens", "input_tokens")
                        if chance.random() < 0.7
                    }
                    or None,
                ]
            )
            for _ in range(chance.randrange(3))
        ]
        key = {"user_id": chance.choice(["ann", "ben"]), "model": chance.choice(["m1", "m2", ""])}
        state = chance.choice(["succeeded", "failed", "running", "queued"])
        at = NOON + chance.randrange(5) * DAY
        turn = await _turn(job_pool, job_store, *reports, at=at, state=state, **key)
        # An attempt's totals may not be there yet.
        if chance.random() < 0.5:
            await job_pool.execute(
                "DELETE FROM agent_attempt_totals WHERE attempt_id IN "
                "(SELECT id FROM agent_attempts WHERE job_id = $1)",
                turn["id"],
            )
        turns.append(
            {
                "user_id": key["user_id"],
                "model": key["model"] or None,
                "bucket": at.date().isoformat(),
                "thread_id": turn["thread_id"],
                "usage": _by_hand(reports, state),
            }
        )

    keys = ("user_id", "model", "bucket", "thread_id")
    usage = await job_store.admin_usage.sums(ALL, by=keys)

    assert usage.total == _together([turn["usage"] for turn in turns])
    for key in keys:
        groups = defaultdict(list)
        for turn in turns:
            groups[turn[key]].append(turn["usage"])
        assert usage.by[key] == {name: _together(each) for name, each in groups.items()}
    # Whatever else is asked for.
    for key in keys:
        assert (await job_store.admin_usage.sums(ALL, by=(key,))).by == {key: usage.by[key]}


def _by_hand(reports: list[dict[str, int] | None], state: str) -> dict[str, Any]:
    ended = state in {"succeeded", "failed"}
    told = [report for report in reports if report]
    if told:
        status = "partial" if ended and len(told) < len(reports) else "available"
    else:
        status = "unavailable" if ended else "pending"
    return {"told": told, "status": status, "active": not ended}


def _together(turns: list[dict[str, Any]]) -> AdminUsageAggregate:
    told = [report for turn in turns for report in turn["told"]]
    known = {
        metric: [report[name] for report in told if name in report]
        for metric, name in usage_sql._METRICS.items()
    }
    counts = dict.fromkeys(("available", "partial", "pending", "unavailable"), 0)
    for turn in turns:
        counts[turn["status"]] += 1
    return AdminUsageAggregate.model_validate(
        {
            "run_count": len(turns),
            "active_runs": sum(turn["active"] for turn in turns),
            "status_counts": counts,
            "totals": {metric: sum(each) if each else None for metric, each in known.items()}
            if told
            else None,
            "unknown_rows": {metric: len(told) - len(each) for metric, each in known.items()}
            if told
            else None,
        }
    )


async def test_a_sum_that_takes_too_long_is_refused(
    job_pool, job_store: Storage, monkeypatch
) -> None:
    await _turn(job_pool, job_store, TOLD)
    monkeypatch.setattr(usage_sql, "_SUMS_TIMEOUT", "20ms")
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("LOCK TABLE agent_spans IN ACCESS EXCLUSIVE MODE")
        with pytest.raises(UsageQueryUnavailable):
            await job_store.admin_usage.sums(ALL, by=("model",))
    assert (await job_store.admin_usage.sums(ALL, by=("model",))).total.run_count == 1

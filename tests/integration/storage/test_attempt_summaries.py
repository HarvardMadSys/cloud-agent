"""Summaries of ended attempts built ahead of the pages that read them, on a real database."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import timedelta

import pytest
from tests.support.context_queries import BASE, OWNER, claude, events, thread

from cloud_agent.storage._sql import attempt_rollups
from cloud_agent.storage.repositories import attempt_summaries, context_queries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_STORED = """
    SELECT a.job_id, s.event_seq AS usage_seq, s.rollup, p.event_seq AS profile_seq, p.profile
    FROM agent_attempts a
    LEFT JOIN agent_attempt_thread_stats s ON s.attempt_id = a.id
    LEFT JOIN agent_attempt_context_profiles p ON p.attempt_id = a.id
    WHERE a.lease_owner = 'ctx-test'
    ORDER BY a.id
"""


async def _stored(db) -> dict[str, tuple[int | None, int | None]]:
    async with db.acquire() as conn:
        rows = await conn.fetch(_STORED)
    return {row["job_id"]: (row["usage_seq"], row["profile_seq"]) for row in rows}


async def _insights(store, **limits):
    return await store.context_queries.insights_page(
        user_id=OWNER,
        since=BASE - timedelta(days=1),
        until=BASE + timedelta(days=1),
        sort="recent",
        cursor=None,
        limit=25,
        pending_cap=100,
        **{"refresh_attempts": 0, "refresh_events": 0, **limits},
    )


async def test_the_usage_page_finds_every_ended_turn_summarized(ledger_db, ledger_store):
    jobs = await thread(ledger_db, ledger_store, "athr_s", turns=3)
    for index, job in enumerate(jobs):
        await events(ledger_db, job, [claude(f"a{index}", 1000), claude(f"b{index}", 2000)])
    assert (await _insights(ledger_store))["pending"] == 3

    seen = await ledger_store.attempt_summaries.settle(before=None, window=100, max_events=1000)

    assert (seen.attempts, seen.events, seen.settled, seen.oldest) == (3, 6, True, None)
    assert await _stored(ledger_db) == dict.fromkeys(jobs, (2, 2))
    page = await _insights(ledger_store)
    assert page["pending"] == 0
    assert page["summary"]["main_requests"] == 6
    again = await ledger_store.attempt_summaries.settle(before=None, window=100, max_events=1000)
    assert (again.attempts, again.settled) == (0, True)

    # An event stored after the end, as a late report is, makes only its own attempt due again.
    await events(ledger_db, jobs[1], [claude("late", 3000)])
    late = await ledger_store.attempt_summaries.settle(before=None, window=100, max_events=1000)
    assert late.attempts == 1
    assert (await _stored(ledger_db))[jobs[1]] == (3, 3)


async def test_what_it_builds_is_what_a_read_would_build(ledger_db, ledger_store):
    [job] = await thread(ledger_db, ledger_store, "athr_same")
    await events(ledger_db, job, [claude("a", 1000), claude("a", 1000), claude("b", 9000)])

    async def built():
        async with ledger_db.acquire() as conn:
            [row] = await conn.fetch(_STORED)
            await conn.execute("DELETE FROM agent_attempt_thread_stats")
            await conn.execute("DELETE FROM agent_attempt_context_profiles")
        return [json.loads(row[name]) for name in ("rollup", "profile")]

    await ledger_store.attempt_summaries.settle(before=None, window=100, max_events=1000)
    ahead = await built()
    await ledger_store.ledger.job_usage_reads(job_id=job, user_id=OWNER)
    await ledger_store.context_queries.thread_context(job_id=job, user_id=OWNER)
    assert await built() == ahead


async def test_a_running_attempt_is_left_to_its_readers(ledger_db, ledger_store):
    [ended, running] = await thread(ledger_db, ledger_store, "athr_run", turns=2)
    for job in (ended, running):
        await events(ledger_db, job, [claude("a", 1000)])
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET status = 'running', finished_at = NULL WHERE job_id = $1",
            running,
        )

    seen = await ledger_store.attempt_summaries.settle(before=None, window=100, max_events=1000)

    assert (seen.attempts, seen.settled) == (1, True)
    assert await _stored(ledger_db) == {ended: (1, 1), running: (None, None)}


async def test_a_pass_starts_nothing_past_its_budget_and_windows_go_back(ledger_db, ledger_store):
    jobs = await thread(ledger_db, ledger_store, "athr_w", turns=4)
    for index, job in enumerate(jobs):
        await events(ledger_db, job, [claude(f"a{index}", 1000), claude(f"b{index}", 2000)])
    settle = ledger_store.attempt_summaries.settle

    first = await settle(before=None, window=2, max_events=1)
    assert (first.attempts, first.settled) == (1, False)
    done = (2, 2)
    assert await _stored(ledger_db) == {
        jobs[0]: (None, None),
        jobs[1]: (None, None),
        jobs[2]: (None, None),
        jobs[3]: done,
    }
    second = await settle(before=None, window=2, max_events=100)
    assert (second.attempts, second.settled) == (1, True)
    third = await settle(before=second.oldest, window=2, max_events=100)
    assert (third.attempts, third.settled) == (2, True)
    assert await _stored(ledger_db) == dict.fromkeys(jobs, done)


async def test_one_unreadable_attempt_does_not_hold_up_the_others(
    ledger_db, ledger_store, monkeypatch
):
    [older, broken] = await thread(ledger_db, ledger_store, "athr_b", turns=2)
    for job in (older, broken):
        await events(ledger_db, job, [claude("a", 1000)])
    build = attempt_summaries.refresh_profiles
    tried: list[str] = []

    async def refresh(conn, targets):
        tried.append(targets[0]["job_id"])
        if targets[0]["job_id"] == broken:
            raise ValueError("unreadable")
        return await build(conn, targets)

    monkeypatch.setattr(attempt_summaries, "refresh_profiles", refresh)
    settle = ledger_store.attempt_summaries.settle
    await settle(before=None, window=100, max_events=1000)
    assert tried == [broken, older]
    assert (await _stored(ledger_db))[older] == (1, 1)

    assert (await settle(before=None, window=100, max_events=1000)).settled
    assert tried == [broken, older], "not tried again while nothing about it changed"
    await events(ledger_db, broken, [claude("b", 2000)])
    await settle(before=None, window=100, max_events=1000)
    assert tried == [broken, older, broken]


async def test_an_attempt_the_deadline_cuts_short_is_not_started_again(
    ledger_db, ledger_store, monkeypatch
):
    [older, endless] = await thread(ledger_db, ledger_store, "athr_e", turns=2)
    for job in (older, endless):
        await events(ledger_db, job, [claude("a", 1000)])
    build = attempt_summaries.refresh_profiles

    async def refresh(conn, targets):
        if targets[0]["job_id"] == endless:
            await asyncio.Event().wait()
        return await build(conn, targets)

    monkeypatch.setattr(attempt_summaries, "refresh_profiles", refresh)
    settle = ledger_store.attempt_summaries.settle
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(1):
            await settle(before=None, window=100, max_events=1000)
    async with asyncio.timeout(10):
        await settle(before=None, window=100, max_events=1000)
    assert (await _stored(ledger_db))[older] == (1, 1)


async def test_events_are_folded_off_the_event_loop(ledger_db, ledger_store, monkeypatch):
    [job] = await thread(ledger_db, ledger_store, "athr_loop")
    await events(ledger_db, job, [claude("a", 1000)])
    threads: list[threading.Thread] = []

    def recorded(fold):
        def run(*args):
            threads.append(threading.current_thread())
            return fold(*args)

        return run

    reduction = context_queries.ContextReduction
    monkeypatch.setattr(reduction, "fold", recorded(reduction.fold))
    monkeypatch.setattr(attempt_rollups, "_fold", recorded(attempt_rollups._fold))
    await ledger_store.attempt_summaries.settle(before=None, window=100, max_events=1000)

    assert len(threads) == 2 and threading.main_thread() not in threads


async def test_insights_read_only_the_new_events_of_a_running_turn(
    ledger_db, ledger_store, monkeypatch
):
    """The page asks every few seconds while a turn runs."""
    [job] = await thread(ledger_db, ledger_store, "athr_poll")
    await events(ledger_db, job, [claude("a", 1000), claude("b", 2000)])
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET status = 'running', finished_at = NULL WHERE job_id = $1",
            job,
        )
    folded: list[int] = []
    fold = context_queries.ContextReduction.fold

    def counted(self, rows):
        folded.append(len(rows))
        return fold(self, rows)

    monkeypatch.setattr(context_queries.ContextReduction, "fold", counted)
    limits = {"refresh_attempts": 10, "refresh_events": 1000}
    await _insights(ledger_store, **limits)
    await events(ledger_db, job, [claude("c", 3000)])
    page = await _insights(ledger_store, **limits)

    assert folded == [2, 1]
    assert page["summary"]["main_requests"] == 3

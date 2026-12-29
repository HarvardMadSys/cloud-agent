"""The admin Overview's counts against real Postgres."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from tests.support.admin_sandboxes import member, seed
from tests.support.agent_jobs import create_job
from tests.support.follow_ups import append_follow_up
from tests.support.local_accounts import (
    LOCAL_SECRET,
    make_account,
)
from tests.support.sandbox_deletions import request_delete

from cloud_agent.accounts import config
from cloud_agent.domain.admin_tokens import SHARED_ADMIN_TOKEN_ACTOR
from cloud_agent.schemas.admin_observability import RunFilters

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def test_waiting_applications_are_counted_with_the_longest_waiting_named(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    none = await storage.admin_overview.pending_applications(named=3)
    assert (none.count, none.oldest_submitted_at, none.names) == (0, None, [])

    accounts = [
        await make_account(storage, f"{name}@example.com", admission="pending")
        for name in ("last", "third", "second", "first")
    ]
    await make_account(storage, "approved@example.com", admission="approved")
    await make_account(storage, "never@example.com")
    oldest = NOW - timedelta(days=10)
    async with pool.acquire() as conn:
        for days, account in enumerate(reversed(accounts)):
            await conn.execute(
                "UPDATE agent_local_admissions SET submitted_at = $2 WHERE account_id = $1",
                account,
                oldest + timedelta(days=days),
            )
        await conn.execute(
            "UPDATE agent_local_accounts SET user_name = 'Ada Marsh' WHERE id = $1", accounts[2]
        )

    waiting = await storage.admin_overview.pending_applications(named=3)

    assert (waiting.count, waiting.oldest_submitted_at) == (4, oldest)
    # Its own name where it has one, else what it signs in with.
    assert waiting.names == ["first@example.com", "Ada Marsh", "third@example.com"]
    # The number the Users page's Waiting view shows.
    counts = await storage.local_accounts.account_counts()
    assert waiting.count == counts["admission:pending"]


async def test_turns_running_and_waiting_leave_out_what_waits_for_its_own_conversation(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    empty = await storage.admin_overview.unfinished_turns()
    assert (empty.running, empty.waiting) == (0, 0)

    running, _waiting, stopping, ended = [
        await create_job(storage, user_id=owner) for owner in ("one", "two", "three", "four")
    ]
    await append_follow_up(pool, parent_job_id=running["id"], user_id="one", prompt="and then")
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", running["id"])
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", ended["id"])
        await conn.execute(
            "UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", stopping["id"]
        )

    turns = await storage.admin_overview.unfinished_turns()

    assert (turns.running, turns.waiting) == (1, 1)
    # Those running are the ones the runs list shows for that state.
    listed = await storage.admin_runs.list_runs(
        filters=RunFilters(state="running"),
        since=datetime.now(UTC) - timedelta(days=90),
        until=datetime.now(UTC),
        cursor=None,
        limit=50,
    )
    assert [run.id for run in listed.runs] == [running["id"]]


async def test_a_deletion_stays_open_however_old_it_is_until_it_ends(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    before = NOW - timedelta(hours=6)
    none = await storage.admin_overview.unfinished_deletions(before=before, named=3)
    assert (none.count, none.oldest) == (0, [])

    async def request(sandbox_id: str, *, hours: int) -> None:
        origin = await seed(pool, storage, sandbox_id, state="stopped")
        await member(pool, sandbox_id, origin, 0)
        assert await request_delete(storage, sandbox_id, discard=True) == "accepted"
        await change(sandbox_id, "deletion_requested_at = $2", NOW - timedelta(hours=hours))

    async def change(sandbox_id: str, assignment: str, *values: object) -> None:
        async with pool.acquire() as conn:
            await conn.execute(
                f"UPDATE agent_sandboxes SET {assignment} WHERE id = $1", sandbox_id, *values
            )

    for number, hours in enumerate((5, 7, 24 * 90, 30, 48), 1):
        await request(f"asbx_{number}", hours=hours)
    # One that ended, and one whose container stayed and serves its chats again.
    await change("asbx_4", "deletion_state = 'deleted'")
    await change("asbx_5", "deletion_state = 'failed'")
    # Nothing goes on until an administrator resumes it.
    await change("asbx_2", "deletion_retry_exhausted_at = $2", NOW)

    open_ = await storage.admin_overview.unfinished_deletions(before=before, named=3)
    first = await storage.admin_overview.unfinished_deletions(before=before, named=1)

    assert [one.sandbox_id for one in open_.oldest] == ["asbx_3", "asbx_2"]
    assert open_.oldest[0].requested_at == NOW - timedelta(days=90)
    assert open_.count == first.count == 2
    assert [one.sandbox_id for one in first.oldest] == ["asbx_3"]


async def test_failed_turns_are_those_the_runs_list_shows_for_the_window(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    since, until = NOW - timedelta(hours=24), NOW
    inside = [await create_job(storage, user_id=f"owner-{n}") for n in range(3)]
    before = await create_job(storage, user_id="owner-early")
    at_end = await create_job(storage, user_id="owner-late")
    cancelled = await create_job(storage, user_id="owner-ok")
    async with pool.acquire() as conn:
        for number, job in enumerate(inside):
            await conn.execute(
                "UPDATE agent_jobs SET state = 'failed', created_at = $2 WHERE id = $1",
                job["id"],
                since + timedelta(hours=number * 8),
            )
        # Outside the window: just before it, and at its end, which it excludes.
        for job, created in ((before, since - timedelta(seconds=1)), (at_end, until)):
            await conn.execute(
                "UPDATE agent_jobs SET state = 'failed', created_at = $2 WHERE id = $1",
                job["id"],
                created,
            )
        await conn.execute(
            "UPDATE agent_jobs SET state = 'cancelled', created_at = $2 WHERE id = $1",
            cancelled["id"],
            NOW - timedelta(hours=1),
        )

    failed = await storage.admin_overview.failed_turns(since=since, until=until)

    assert failed.count == 3
    # None of them had reached a host.
    assert failed.most_on is None
    listed = await storage.admin_runs.list_runs(
        filters=RunFilters(state="failed"), since=since, until=until, cursor=None, limit=50
    )
    assert {run.id for run in listed.runs} == {job["id"] for job in inside}


async def test_failed_turns_name_the_host_most_of_them_last_ran_on(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    async def fail(*hosts: str) -> None:
        """A failed turn that these hosts tried, one after another."""
        job = await create_job(storage)
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET state = 'failed', created_at = $2 WHERE id = $1",
                job["id"],
                NOW - timedelta(hours=1),
            )
            for number, host in enumerate(hosts, 1):
                await conn.execute(
                    "INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner, "
                    "lease_generation, lease_expires_at, status, host_id, started_at, finished_at) "
                    "VALUES ($1, $2, $3, 'test', 1, NOW(), 'finished', $4, NOW(), NOW())",
                    job["id"],
                    job["thread_id"],
                    number,
                    host,
                )

    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_runner_hosts (host, labels) VALUES ('host-a', '{}'), "
            """('host-b', '{"physical_host": "maple"}')"""
        )
    await fail()
    await fail("host-a")
    # Tried first by another host, and counted for the last.
    await fail("host-a", "host-b")
    await fail("host-b")

    failed = await storage.admin_overview.failed_turns(since=NOW - timedelta(hours=24), until=NOW)

    assert failed.count == 4
    assert failed.most_on is not None
    assert (failed.most_on.host, failed.most_on.name, failed.most_on.count) == (
        "host-b",
        "maple",
        2,
    )


async def test_a_forks_copied_failures_are_not_new_failures(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    since, until = NOW - timedelta(hours=24), NOW
    source, copy, own = [await create_job(storage, user_id="owner") for _ in range(3)]
    async with pool.acquire() as conn:
        for job, created, copied_from in (
            (source, NOW - timedelta(days=30), None),
            # A Fork writes its copies with their final state and the time of the Fork.
            (copy, NOW - timedelta(hours=2), source["id"]),
            (own, NOW - timedelta(hours=1), None),
        ):
            await conn.execute(
                "UPDATE agent_jobs SET state = 'failed', created_at = $2, "
                "fork_source_job_id = $3 WHERE id = $1",
                job["id"],
                created,
                copied_from,
            )

    assert (await storage.admin_overview.failed_turns(since=since, until=until)).count == 1
    for filters in (RunFilters(state="failed"), RunFilters()):
        listed = await storage.admin_runs.list_runs(
            filters=filters, since=since, until=until, cursor=None, limit=50
        )
        assert [run.id for run in listed.runs] == [own["id"]]


async def test_shared_token_entries_are_counted_from_the_window_start(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    since = NOW - timedelta(days=7)
    assert await storage.admin_overview.shared_token_actions(since=since) == (0, None)

    rows = [
        # The shared token, inside the window, the first at its very start.
        ("admin-token", since),
        ("admin-token", NOW - timedelta(hours=3)),
        # The shared token before the window, and other actors inside it.
        ("admin-token", since - timedelta(seconds=1)),
        ("deployment-bootstrap", NOW - timedelta(hours=1)),
        ("admin:u-1", NOW - timedelta(hours=1)),
        ("operator:alice", NOW - timedelta(hours=1)),
    ]
    async with pool.acquire() as conn:
        for actor, created in rows:
            await conn.execute(
                "INSERT INTO agent_admin_audit_log "
                "(action, actor_id, admin_ip, success, target_type, target_id, outcome, "
                "created_at) "
                "VALUES ('agent.settings.update', $1, '203.0.113.9', TRUE, 'setting', "
                "'application', 'applied', $2)",
                actor,
                created,
            )

    assert await storage.admin_overview.shared_token_actions(since=since) == (
        2,
        NOW - timedelta(hours=3),
    )
    # The rows the Audit log lists for that actor.
    listed = await storage.audit_log.list_admin_actions(limit=10)
    assert sum(1 for row in listed if row["actor_id"] == SHARED_ADMIN_TOKEN_ACTOR) == 3

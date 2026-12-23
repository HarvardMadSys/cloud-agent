"""The admin Overview's counts against real Postgres."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.local_accounts import (
    LOCAL_SECRET,
    make_account,
)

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


async def test_waiting_applications_are_counted_with_the_oldest_submission(
    pool: asyncpg.Pool, storage: Storage
) -> None:
    assert await storage.admin_overview.pending_applications() == (0, None)

    old = await make_account(storage, "old@example.com", admission="pending")
    await make_account(storage, "new@example.com", admission="pending")
    await make_account(storage, "approved@example.com", admission="approved")
    await make_account(storage, "never@example.com")
    oldest = NOW - timedelta(days=10)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_admissions SET submitted_at = $2 WHERE account_id = $1",
            old,
            oldest,
        )

    waiting, since = await storage.admin_overview.pending_applications()

    assert (waiting, since) == (2, oldest)
    # The number the Users page's Waiting view shows.
    counts = await storage.local_accounts.account_counts()
    assert waiting == counts["admission:pending"]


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

    count = await storage.admin_overview.failed_turns(since=since, until=until)

    assert count == 3
    listed = await storage.admin_runs.list_runs(
        filters=RunFilters(state="failed"), since=since, until=until, cursor=None, limit=50
    )
    assert {run.id for run in listed.runs} == {job["id"] for job in inside}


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

    assert await storage.admin_overview.failed_turns(since=since, until=until) == 1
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

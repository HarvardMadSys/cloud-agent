"""The admin Overview's two counts against real Postgres.

Each count must agree with the list the Overview links to: applications with
the Users page's Waiting count, and failed turns with the admin runs list for
``state=failed`` over the same window.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.local_accounts import (
    LOCAL_SECRET,
    make_account,
    pool as pool,
    storage as storage,
)

from cloud_agent.accounts import config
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

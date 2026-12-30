"""What the fixtures do to a worker's database between tests.

It is migrated once, and again only after a test walked it back. What a Send now still
delivers has ended before the tables are emptied.
"""

from __future__ import annotations

import asyncio

import pytest
from tests.support import db
from tests.support.local_accounts import close_pool, open_pool
from tests.support.migrations import downgrade_to, head_revisions

from cloud_agent.application.messages import send_now

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _recorded(pool) -> set[str]:
    async with pool.acquire() as conn:
        return {
            row["version_num"]
            for row in await conn.fetch("SELECT version_num FROM alembic_version")
        }


async def test_a_database_at_head_is_not_migrated_again(request, monkeypatch):
    async with db.emptied_database(request):
        pass
    runs: list[object] = []
    monkeypatch.setattr(db, "apply_migrations", runs.append)

    async with db.emptied_database(request) as pool:
        assert await _recorded(pool) == head_revisions()
    assert runs == []


async def test_a_database_walked_back_is_at_head_for_the_next_test(request):
    async with db.emptied_database(request) as pool:
        downgrade_to(db.db_config(), "-1")
        assert await _recorded(pool) != head_revisions()

    async with db.emptied_database(request) as pool:
        assert await _recorded(pool) == head_revisions()


@pytest.mark.parametrize("fixture", ["emptied_database", "close_pool"])
async def test_a_delivery_still_running_ends_before_the_tables_are_emptied(
    fixture, request, monkeypatch
):
    running: list[bool] = []
    reset = db.reset_agent_tables

    async def watched_reset(conn, **options):
        running.append(bool(send_now._hand_overs))
        await reset(conn, **options)

    monkeypatch.setattr(db, "reset_agent_tables", watched_reset)
    monkeypatch.setattr("tests.support.local_accounts.reset_agent_tables", watched_reset)

    if fixture == "emptied_database":
        async with db.emptied_database(request):
            send_now.start_send_now_handover(asyncio.sleep(60))
    else:
        pool = await open_pool()
        send_now.start_send_now_handover(asyncio.sleep(60))
        await close_pool(pool)

    assert running == [False, False]

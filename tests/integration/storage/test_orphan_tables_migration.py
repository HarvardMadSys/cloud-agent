"""``0132_drop_orphan_tables`` against a real database.

It drops the five tables nothing reads, and the two functions the snapshot
tables' triggers called. The MCP catalogue the control plane reads stays. The
downgrade puts every table back, empty, with its triggers and functions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0131_thread_stats_resume_state"
_THIS = "0132_drop_orphan_tables"
_TABLES = {
    "agent_user_model_preferences",
    "agent_pr_archive_checks",
    "agent_sandbox_snapshots",
    "agent_snapshot_jobs",
    "agent_mcp_catalog_cache",
}
_FUNCTIONS = {"agent_notify_publication_changed", "agent_notify_background_snapshot_state"}
_TRIGGERS = {
    "agent_sandbox_snapshots_publication_changed",
    "agent_sandbox_snapshots_background",
}


async def _standing(pool: asyncpg.Pool) -> tuple[set[str], set[str], set[str]]:
    """Which of the tables, functions and snapshot triggers exist."""
    async with pool.acquire() as conn:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])", list(_TABLES)
        )
        functions = await conn.fetch(
            "SELECT proname FROM pg_proc WHERE proname = ANY($1::text[])", list(_FUNCTIONS)
        )
        triggers = await conn.fetch(
            "SELECT tgname FROM pg_trigger WHERE tgname = ANY($1::text[])", list(_TRIGGERS)
        )
    return (
        {row["tablename"] for row in tables},
        {row["proname"] for row in functions},
        {row["tgname"] for row in triggers},
    )


async def _clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_mcp_catalog_snapshots")


@pytest.mark.asyncio
async def test_what_nothing_reads_goes_and_the_catalogue_stays(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == (_TABLES, _FUNCTIONS, _TRIGGERS)
        async with pool.acquire() as conn:
            # As an earlier release left them: a model pin and the old cache.
            await conn.execute(
                "INSERT INTO agent_user_model_preferences (user_id, default_model) "
                "VALUES ('u-1', 'gateway-model')"
            )
            await conn.execute(
                "INSERT INTO agent_mcp_catalog_cache (entries, synced_at) VALUES ('[]', NOW())"
            )
            await conn.execute(
                "INSERT INTO agent_mcp_catalog_snapshots (entries, synced_at, generation) "
                'VALUES (\'[{"name": "kept"}]\', NOW(), 1)'
            )

        apply_migrations(config, _THIS)

        assert await _standing(pool) == (set(), set(), set())
        async with pool.acquire() as conn:
            kept = await conn.fetchval(
                "SELECT entries -> 0 ->> 'name' FROM agent_mcp_catalog_snapshots"
            )
        assert kept == "kept"
    finally:
        apply_migrations(config)
        await _clean_up(pool)


@pytest.mark.asyncio
async def test_a_downgrade_puts_the_tables_back_empty_with_their_triggers(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == (_TABLES, _FUNCTIONS, _TRIGGERS)
        async with pool.acquire() as conn:
            for table in _TABLES:
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 0, table
            anchor = await conn.fetchval(
                "SELECT condeferred FROM pg_constraint "
                "WHERE conname = 'fk_agent_sandbox_snapshots_anchor_included'"
            )
        # The snapshot's anchor is still checked at commit, as the baseline made it.
        assert anchor is True
        apply_migrations(config, _THIS)
        assert await _standing(pool) == (set(), set(), set())
    finally:
        apply_migrations(config)

"""``0133_drop_host_late_settings`` against a real database.

It drops ``agent_runner_hosts.settings_late_imported`` and keeps every host row
and every other column as they were. A downgrade adds the column back, empty.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0131_thread_stats_resume_state"
_THIS = "0133_drop_host_late_settings"
_HOSTS = ("runner-imported", "runner-new")


async def _has_column(pool: asyncpg.Pool) -> bool:
    async with pool.acquire() as conn:
        return bool(
            await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'agent_runner_hosts' "
                "AND column_name = 'settings_late_imported')"
            )
        )


async def _store_as_before(pool: asyncpg.Pool) -> None:
    """One host whose import is done and offered the lease, and one not imported yet."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_runner_hosts
                (host, credential_hash, settings_desired, settings_local, settings_imported,
                 settings_import_excluded, settings_late_imported)
            VALUES ($1, 'credential-a', $3::jsonb, $4::jsonb, TRUE,
                    ARRAY['agent_timeout_s'], ARRAY['lease_ttl_s']),
                   ($2, 'credential-b', '{}'::jsonb, NULL, FALSE, '{}'::text[], '{}'::text[])
            """,
            *_HOSTS,
            json.dumps({"lease_ttl_s": 300}),
            json.dumps({"lease_ttl_s": 300, "agent_timeout_s": 7200}),
        )


async def _rows(pool: asyncpg.Pool) -> dict[str, dict[str, Any]]:
    """Both hosts, every column but the dropped one."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM agent_runner_hosts WHERE host = ANY($1::text[])", list(_HOSTS)
        )
    assert len(rows) == len(_HOSTS)
    return {
        row["host"]: {
            key: value for key, value in dict(row).items() if key != "settings_late_imported"
        }
        for row in rows
    }


@pytest.mark.asyncio
async def test_the_column_goes_and_every_host_row_stays(pool) -> None:
    config = _db_config()
    assert not await _has_column(pool)
    downgrade_to(config, _BEFORE)
    try:
        assert await _has_column(pool)
        await _store_as_before(pool)
        before = await _rows(pool)

        apply_migrations(config, _THIS)

        assert not await _has_column(pool)
        assert await _rows(pool) == before
    finally:
        apply_migrations(config)


@pytest.mark.asyncio
async def test_a_downgrade_adds_the_column_back_empty(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        await _store_as_before(pool)
        apply_migrations(config, _THIS)

        downgrade_to(config, _BEFORE)

        assert await _has_column(pool)
        async with pool.acquire() as conn:
            offered = {
                row["host"]: row["settings_late_imported"]
                for row in await conn.fetch(
                    "SELECT host, settings_late_imported FROM agent_runner_hosts "
                    "WHERE host = ANY($1::text[])",
                    list(_HOSTS),
                )
            }
        assert offered == {host: [] for host in _HOSTS}
    finally:
        apply_migrations(config)
    assert not await _has_column(pool)

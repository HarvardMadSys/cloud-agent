"""``0134_finish_late_settings_import`` against a real database.

A host whose first import was complete before the runner lease became a host
setting, and that has not reported since, is settled as its next report would
have been: one whose stored report carries the lease imports it now, under the
import's rules, and one whose report predates the lease imports again from
its next complete report. ``settings_late_imported`` stays for a later revision
to drop. Running the revision again changes nothing. The downgrade keeps what
it settled and records every completed first import as having offered the
lease, so the earlier release imports no lease late.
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

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0133_drop_background_wakeups"
_THIS = "0134_finish_late_settings_import"
_PREFIX = "late-import-"
#: A runner report from before the lease was a host setting.
_OLD_REPORT = {"agent_timeout_s": 7200, "source_import_max_mib": 1024}


async def _add(
    conn: asyncpg.Connection,
    name: str,
    *,
    local: dict[str, Any],
    imported: bool = True,
    offered: tuple[str, ...] = (),
    desired: dict[str, Any] | None = None,
    excluded: tuple[str, ...] = (),
) -> None:
    await conn.execute(
        """
        INSERT INTO agent_runner_hosts (host, settings_local, settings_desired,
            settings_imported, settings_late_imported, settings_import_excluded)
        VALUES ($1, $2::jsonb, $3::jsonb, $4, $5::text[], $6::text[])
        """,
        _PREFIX + name,
        json.dumps(local),
        json.dumps(desired or {}),
        imported,
        list(offered),
        list(excluded),
    )


async def _hosts(pool: asyncpg.Pool) -> dict[str, tuple[dict[str, Any], bool]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT host, settings_desired::text AS desired, settings_imported "
            "FROM agent_runner_hosts WHERE host LIKE $1",
            _PREFIX + "%",
        )
    return {
        row["host"].removeprefix(_PREFIX): (json.loads(row["desired"]), row["settings_imported"])
        for row in rows
    }


async def _offered(pool: asyncpg.Pool) -> dict[str, list[str]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT host, settings_late_imported FROM agent_runner_hosts WHERE host LIKE $1",
            _PREFIX + "%",
        )
    return {row["host"].removeprefix(_PREFIX): list(row["settings_late_imported"]) for row in rows}


async def _column_stands(pool: asyncpg.Pool) -> bool:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'agent_runner_hosts' AND column_name = 'settings_late_imported')"
        )


async def _clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_runner_hosts WHERE host LIKE $1", _PREFIX + "%")


async def test_each_host_never_offered_the_lease_is_settled(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        assert await _column_stands(pool)
        async with pool.acquire() as conn:
            reported = {**_OLD_REPORT, "lease_ttl_s": 300}
            await _add(conn, "reported", local=reported, desired={"agent_timeout_s": 7200})
            await _add(conn, "reported-float", local={**_OLD_REPORT, "lease_ttl_s": 300.0})
            await _add(conn, "reported-default", local={**_OLD_REPORT, "lease_ttl_s": 120})
            await _add(conn, "reported-out-of-range", local={**_OLD_REPORT, "lease_ttl_s": 30})
            await _add(conn, "reported-reset", local=reported, excluded=("lease_ttl_s",))
            await _add(conn, "reported-set", local=reported, desired={"lease_ttl_s": 600})
            await _add(conn, "offered", local=reported, offered=("lease_ttl_s",))
            await _add(conn, "silent", local=_OLD_REPORT, desired={"agent_timeout_s": 7200})
            await _add(conn, "never-imported", local=_OLD_REPORT, imported=False)

        apply_migrations(config, _THIS)

        assert await _column_stands(pool)
        assert await _hosts(pool) == {
            "reported": ({"agent_timeout_s": 7200, "lease_ttl_s": 300}, True),
            "reported-float": ({"lease_ttl_s": 300}, True),
            "reported-default": ({}, True),
            "reported-out-of-range": ({}, True),
            "reported-reset": ({}, True),
            "reported-set": ({"lease_ttl_s": 600}, True),
            "offered": ({}, True),
            # Its next complete report imports again, the lease included.
            "silent": ({"agent_timeout_s": 7200}, False),
            "never-imported": ({}, False),
        }
    finally:
        apply_migrations(config)
        await _clean_up(pool)


async def test_a_lease_set_for_every_server_is_not_imported(pool) -> None:
    config = _db_config()
    async with pool.acquire() as conn:
        before = await conn.fetchval("SELECT host_settings::text FROM agent_runner_policy WHERE id")
    downgrade_to(config, _BEFORE)
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_runner_policy (id, host_settings) "
                "VALUES (TRUE, '{\"lease_ttl_s\": 180}'::jsonb) "
                "ON CONFLICT (id) DO UPDATE SET host_settings = EXCLUDED.host_settings"
            )
            await _add(conn, "reported", local={**_OLD_REPORT, "lease_ttl_s": 300})
        apply_migrations(config, _THIS)
        assert await _hosts(pool) == {"reported": ({}, True)}
    finally:
        apply_migrations(config)
        await _clean_up(pool)
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runner_policy SET host_settings = $1::jsonb WHERE id",
                before or "{}",
            )


async def test_the_downgrade_records_completed_imports_and_a_rerun_changes_nothing(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        async with pool.acquire() as conn:
            await _add(conn, "reported", local={**_OLD_REPORT, "lease_ttl_s": 300})
            await _add(conn, "silent", local=_OLD_REPORT)
        apply_migrations(config, _THIS)
        settled = await _hosts(pool)
        assert settled == {
            "reported": ({"lease_ttl_s": 300}, True),
            "silent": ({}, False),
        }

        downgrade_to(config, _BEFORE)
        assert await _hosts(pool) == settled
        # The earlier release must not import a lease late for a host whose
        # first import completed, so the downgrade records it as offered.
        assert await _offered(pool) == {"reported": ["lease_ttl_s"], "silent": []}

        apply_migrations(config, _THIS)
        assert await _hosts(pool) == settled
    finally:
        apply_migrations(config)
        await _clean_up(pool)

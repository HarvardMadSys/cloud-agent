"""``0131_drop_background_wakeups`` against a real database.

Nothing listens on ``agent_background_work`` any more. The revision drops the
triggers that notified it, and their two functions; a finished job then
notifies nothing there, and the owner's stream still hears of it. The
downgrade puts the triggers back as ``0032`` made them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.integration.storage.test_agent_job_store import (
    _create_job,
    pool as pool,
    store as store,
)
from tests.integration.storage.test_push_usage_and_workers import _listen
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent.workers.owner_change_signal import CHANNEL as OWNER

if TYPE_CHECKING:
    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0130_drop_orphan_tables"
_THIS = "0131_drop_background_wakeups"
_BACKGROUND = "agent_background_work"
_TRIGGERS = {
    "agent_jobs_snapshot_due",
    "agent_attempts_ledger_due",
    "agent_thread_sandbox_memberships_quiet",
    "agent_sandboxes_snapshot_due",
    "agent_sandboxes_import_due",
    "agent_attempt_ledger_refresh_scheduled",
}
_FUNCTIONS = {"agent_wake_background_from_trigger", "agent_notify_background"}


async def _standing(pool: asyncpg.Pool) -> tuple[set[str], set[str]]:
    async with pool.acquire() as conn:
        triggers = await conn.fetch(
            "SELECT tgname FROM pg_trigger WHERE tgname = ANY($1::text[])", list(_TRIGGERS)
        )
        functions = await conn.fetch(
            "SELECT proname FROM pg_proc WHERE proname = ANY($1::text[])", list(_FUNCTIONS)
        )
    return {row["tgname"] for row in triggers}, {row["proname"] for row in functions}


async def _cancel(pool: asyncpg.Pool, job_id: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job_id)


async def test_a_finished_job_wakes_no_background_worker(store, pool) -> None:
    config = _db_config()
    job = await _create_job(store)
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == (_TRIGGERS, _FUNCTIONS)
        apply_migrations(config, _THIS)
        assert await _standing(pool) == (set(), set())

        background = await _listen(_BACKGROUND)
        owner = await _listen(OWNER)
        try:
            await _cancel(pool, job["id"])
            assert await background.until_quiet(pool) == []
            heard = await owner.until_quiet(pool)
            assert any(job["id"] in payload for payload in heard)
        finally:
            await background.connection.close()
            await owner.connection.close()
    finally:
        apply_migrations(config)


async def test_a_downgrade_puts_the_wakeups_back(store, pool) -> None:
    config = _db_config()
    job = await _create_job(store)
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == (_TRIGGERS, _FUNCTIONS)
        background = await _listen(_BACKGROUND)
        try:
            await _cancel(pool, job["id"])
            assert await background.until_quiet(pool) == ["snapshot"]
        finally:
            await background.connection.close()
    finally:
        apply_migrations(config)
    assert await _standing(pool) == (set(), set())

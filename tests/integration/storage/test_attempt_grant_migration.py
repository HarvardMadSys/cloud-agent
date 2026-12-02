"""``0135_drop_attempt_grant`` against a real database.

The attempt's Gateway grant goes with its index, and so do the attempt
ledger's two usage triggers and their function. The ledger and the
membership's and the Fork's grant columns stay for a later revision: the
control plane this release replaces still writes them. The downgrade puts the
column, the index, the triggers and the function back.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.integration.storage.test_agent_job_store import (
    _reserve_shared_chat,
    pool as pool,
    store as store,
)
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0134_finish_late_settings_import"
_THIS = "0135_drop_attempt_grant"
_TRIGGERS = {"agent_attempt_ledger_usage_inserted", "agent_attempt_ledger_usage_changed"}
#: What the control plane being replaced still writes: a later revision drops it.
_KEPT_COLUMNS = {
    ("agent_thread_sandbox_memberships", "residency_grant_id"),
    ("agent_thread_sandbox_memberships", "residency_binding_id"),
    ("agent_session_forks", "previous_source_grant_id"),
    ("agent_session_forks", "previous_target_grant_id"),
}


async def _standing(pool: asyncpg.Pool) -> dict[str, object]:
    """What of the attempt's grant, the ledger's hints and the kept grant state exists."""
    async with pool.acquire() as conn:
        columns = {
            (row["table_name"], row["column_name"])
            for row in await conn.fetch(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = ANY($1::text[])",
                ["grant_id", *(column for _, column in _KEPT_COLUMNS)],
            )
        }
        return {
            "attempt_grant": ("agent_attempts", "grant_id") in columns,
            "grant_index": await conn.fetchval(
                "SELECT to_regclass('idx_agent_attempts_grant') IS NOT NULL"
            ),
            "function": await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'agent_notify_usage_changed')"
            ),
            "triggers": {
                row["tgname"]
                for row in await conn.fetch(
                    "SELECT tgname FROM pg_trigger WHERE tgname = ANY($1::text[])", list(_TRIGGERS)
                )
            },
            "ledger": await conn.fetchval("SELECT to_regclass('agent_attempt_ledger') IS NOT NULL"),
            "kept": columns & _KEPT_COLUMNS,
        }


_BEFORE_STANDING = {
    "attempt_grant": True,
    "grant_index": True,
    "function": True,
    "triggers": _TRIGGERS,
    "ledger": True,
    "kept": _KEPT_COLUMNS,
}
_AFTER_STANDING = {
    "attempt_grant": False,
    "grant_index": False,
    "function": False,
    "triggers": set(),
    "ledger": True,
    "kept": _KEPT_COLUMNS,
}


async def test_the_attempts_grant_and_the_ledgers_hints_go(store, pool) -> None:
    config = _db_config()
    job, claim, _sandbox = await _reserve_shared_chat(store)
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == _BEFORE_STANDING
        async with pool.acquire() as conn:
            # As an earlier release left them: the attempt's grant, and the
            # ledger row that copied it.
            await conn.execute(
                "UPDATE agent_attempts SET grant_id = 'agr-old' WHERE id = $1", claim["attempt_id"]
            )
            await conn.execute(
                "INSERT INTO agent_attempt_ledger "
                "(attempt_id, grant_id, residency_generation, binding_id, window_since) "
                "VALUES ($1, 'agr-old', 1, 'binding-old', NOW())",
                claim["attempt_id"],
            )

        apply_migrations(config, _THIS)

        assert await _standing(pool) == _AFTER_STANDING
        async with pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT job_id FROM agent_attempts WHERE id = $1", claim["attempt_id"]
                )
                == job["id"]
            )
            # The ledger stays, rows and all, until a later revision drops it.
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_attempt_ledger WHERE attempt_id = $1",
                    claim["attempt_id"],
                )
                == 1
            )
            await conn.execute("DELETE FROM agent_attempt_ledger")
    finally:
        apply_migrations(config)


async def test_a_downgrade_puts_the_grant_and_the_hints_back(store, pool) -> None:
    config = _db_config()
    _job, claim, _sandbox = await _reserve_shared_chat(store)
    assert await _standing(pool) == _AFTER_STANDING
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == _BEFORE_STANDING
        async with pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT grant_id FROM agent_attempts WHERE id = $1", claim["attempt_id"]
                )
                is None
            )
        apply_migrations(config, _THIS)
        assert await _standing(pool) == _AFTER_STANDING
    finally:
        apply_migrations(config)

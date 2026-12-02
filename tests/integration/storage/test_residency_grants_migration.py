"""``0135_drop_residency_grants`` against a real database.

What an earlier release kept of the Gateway's grants goes: the attempt ledger
with its two usage triggers and their function, the membership's grant and
binding, a Fork's previous grants and an attempt's own. The conversation, its
attempt and its residency stay. The downgrade puts every one of them back,
empty.
"""

from __future__ import annotations

import asyncpg
import pytest
from tests.integration.storage.test_agent_job_store import (
    _reserve_shared_chat,
    pool as pool,
    store as store,
)
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0134_finish_late_settings_import"
_THIS = "0135_drop_residency_grants"
_COLUMNS = {
    ("agent_thread_sandbox_memberships", "residency_grant_id"),
    ("agent_thread_sandbox_memberships", "residency_binding_id"),
    ("agent_session_forks", "previous_source_grant_id"),
    ("agent_session_forks", "previous_target_grant_id"),
    ("agent_attempts", "grant_id"),
}
_TRIGGERS = {"agent_attempt_ledger_usage_inserted", "agent_attempt_ledger_usage_changed"}


async def _standing(pool: asyncpg.Pool) -> dict[str, object]:
    """Which of the ledger, its function, triggers and indexes, and the columns exist."""
    async with pool.acquire() as conn:
        columns = await conn.fetch(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = ANY($1::text[])",
            [column for _, column in _COLUMNS],
        )
        return {
            "ledger": await conn.fetchval("SELECT to_regclass('agent_attempt_ledger') IS NOT NULL"),
            "function": await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'agent_notify_usage_changed')"
            ),
            "triggers": {
                row["tgname"]
                for row in await conn.fetch(
                    "SELECT tgname FROM pg_trigger WHERE tgname = ANY($1::text[])", list(_TRIGGERS)
                )
            },
            "grant_index": await conn.fetchval(
                "SELECT to_regclass('idx_agent_attempts_grant') IS NOT NULL"
            ),
            "columns": {
                (row["table_name"], row["column_name"])
                for row in columns
                if (row["table_name"], row["column_name"]) in _COLUMNS
            },
        }


_ALL = {
    "ledger": True,
    "function": True,
    "triggers": _TRIGGERS,
    "grant_index": True,
    "columns": _COLUMNS,
}
_NONE = {
    "ledger": False,
    "function": False,
    "triggers": set(),
    "grant_index": False,
    "columns": set(),
}


async def test_the_grants_go_and_the_residency_stays(store, pool) -> None:
    config = _db_config()
    job, claim, sandbox = await _reserve_shared_chat(store)
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == _ALL
        async with pool.acquire() as conn:
            # As an earlier release left them: a residency with its grant, the
            # attempt's grant, and the ledger row that copied it.
            await conn.execute(
                "UPDATE agent_thread_sandbox_memberships SET residency_generation = 1, "
                "residency_status = 'hot', residency_lease_expires_at = NOW() + INTERVAL '1 hour', "
                "residency_grant_id = 'agr-old', residency_binding_id = 'binding-old' "
                "WHERE thread_id = $1",
                job["thread_id"],
            )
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

        assert await _standing(pool) == _NONE
        async with pool.acquire() as conn:
            member = await conn.fetchrow(
                "SELECT sandbox_id, residency_generation, residency_status "
                "FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
                job["thread_id"],
            )
            attempt = await conn.fetchval(
                "SELECT job_id FROM agent_attempts WHERE id = $1", claim["attempt_id"]
            )
        assert dict(member) == {
            "sandbox_id": sandbox["sandbox_id"],
            "residency_generation": 1,
            "residency_status": "hot",
        }
        assert attempt == job["id"]
    finally:
        apply_migrations(config)


async def test_a_downgrade_puts_the_ledger_and_the_columns_back_empty(store, pool) -> None:
    config = _db_config()
    job, claim, _sandbox = await _reserve_shared_chat(store)
    assert await _standing(pool) == _NONE
    downgrade_to(config, _BEFORE)
    try:
        assert await _standing(pool) == _ALL
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT count(*) FROM agent_attempt_ledger") == 0
            assert (
                await conn.fetchval(
                    "SELECT residency_grant_id IS NULL AND residency_binding_id IS NULL "
                    "FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
                    job["thread_id"],
                )
                is True
            )
            assert (
                await conn.fetchval(
                    "SELECT grant_id FROM agent_attempts WHERE id = $1", claim["attempt_id"]
                )
                is None
            )
            # The ledger still refuses a second copy of one attempt's grant.
            insert = (
                "INSERT INTO agent_attempt_ledger "
                "(attempt_id, grant_id, residency_generation, binding_id, window_since) "
                "VALUES ($1, 'agr-again', 1, 'binding', NOW())"
            )
            await conn.execute(insert, claim["attempt_id"])
            with pytest.raises(asyncpg.UniqueViolationError, match="uq_agent_attempt_ledger_grant"):
                await conn.execute(insert, claim["attempt_id"])
            await conn.execute("DELETE FROM agent_attempt_ledger")
        apply_migrations(config, _THIS)
        assert await _standing(pool) == _NONE
    finally:
        apply_migrations(config)

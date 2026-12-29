"""The migration 0198: two tables and four columns go, and every other value stays."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import reserve_shared_chat
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.model_connections import OWNER_ID, use_test_cipher, verified_connection

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0197_host_loops"
_REVISION = "0198_drop_unused_tables"
_TABLES = ("agent_model_connection_scan_keys", "agent_native_session_edges")
_COLUMNS = {
    "agent_cloudlab_autoscaling_policy": {"slot_policy"},
    "agent_jobs": {"goal_repair_round", "goal_report_evidence", "goal_report_digest"},
}


async def _schema(pool: asyncpg.Pool) -> dict[str, set[tuple[Any, ...]]]:
    """Every column, constraint, index and trigger, whatever the order of the columns."""
    reads = {
        "columns": """
            SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                   pg_get_expr(d.adbin, d.adrelid)
            FROM pg_class c
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
            WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
        """,
        "constraints": """
            SELECT conrelid::regclass::text, conname::text, pg_get_constraintdef(oid)
            FROM pg_constraint WHERE connamespace = 'public'::regnamespace
        """,
        "indexes": "SELECT indexname::text, indexdef FROM pg_indexes WHERE schemaname = 'public'",
        "triggers": "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal",
    }
    return {name: {tuple(row) for row in await pool.fetch(sql)} for name, sql in reads.items()}


async def test_the_unused_go_and_the_rest_of_each_row_stays(
    upgrade_store: Storage, mcp_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_test_cipher(monkeypatch)
    connection = await verified_connection(upgrade_store, OWNER_ID)
    job, _claim, sandbox = await reserve_shared_chat(upgrade_store, user_id=OWNER_ID)
    downgrade_to(db_config(), _BEFORE)
    schema = await _schema(mcp_pool)
    await mcp_pool.execute(
        "INSERT INTO agent_model_connection_scan_keys "
        "(sandbox_id, connection_id, credential_revision, thread_id, key_ciphertext) "
        "VALUES ($1, $2, 1, $3, 'a copy')",
        sandbox["sandbox_id"],
        connection["id"],
        job["thread_id"],
    )
    await mcp_pool.execute(
        "UPDATE agent_jobs SET goal_repair_round = 1, goal_report_evidence = '[\"seen\"]', "
        "goal_report_digest = 'digest' WHERE id = $1",
        job["id"],
    )
    await mcp_pool.execute(
        """UPDATE agent_cloudlab_autoscaling_policy SET slot_policy = '{"a":1}'"""
    )
    kept = {
        table: await mcp_pool.fetchval(
            f"SELECT jsonb_agg(to_jsonb(t) - $1::text[] ORDER BY t.id) FROM {table} t",
            sorted(columns),
        )
        for table, columns in _COLUMNS.items()
    }

    apply_migrations(db_config(), _REVISION)

    for table in _TABLES:
        assert await mcp_pool.fetchval("SELECT to_regclass($1)", table) is None
    for table in _COLUMNS:
        assert (
            await mcp_pool.fetchval(f"SELECT jsonb_agg(to_jsonb(t) ORDER BY t.id) FROM {table} t")
            == kept[table]
        )
    dropped = {
        kind: {row for row in rows if row not in after}
        for (kind, rows), after in zip(
            schema.items(), (await _schema(mcp_pool)).values(), strict=True
        )
    }
    assert {(row[0], row[1]) for row in dropped["columns"] if row[0] not in _TABLES} == {
        (table, column) for table, columns in _COLUMNS.items() for column in columns
    }
    assert {row[1] for row in dropped["constraints"] if row[0] not in _TABLES} == {
        "agent_cloudlab_autoscaling_slot_object"
    }
    assert not dropped["triggers"]

    downgrade_to(db_config(), _BEFORE)
    assert await _schema(mcp_pool) == schema
    for table in _TABLES:
        assert await mcp_pool.fetchval(f"SELECT COUNT(*) FROM {table}") == 0


async def test_applied_again_it_does_what_a_missed_lock_left(
    upgrade_store: Storage, mcp_pool: asyncpg.Pool
) -> None:
    downgrade_to(db_config(), _BEFORE)
    schema = await _schema(mcp_pool)
    async with mcp_pool.acquire() as conn, conn.transaction():
        await conn.execute("LOCK TABLE agent_session_forks IN ACCESS SHARE MODE")
        with pytest.raises(Exception, match="lock timeout"):
            apply_migrations(db_config(), _REVISION)
    assert await mcp_pool.fetchval("SELECT to_regclass('agent_native_session_edges')") is not None

    apply_migrations(db_config(), _REVISION)

    for table in _TABLES:
        assert await mcp_pool.fetchval("SELECT to_regclass($1)", table) is None

    async with mcp_pool.acquire() as conn, conn.transaction():
        await conn.execute("LOCK TABLE agent_threads IN ROW EXCLUSIVE MODE")
        with pytest.raises(Exception, match="lock timeout"):
            downgrade_to(db_config(), _BEFORE)
    assert await mcp_pool.fetchval("SELECT to_regclass('agent_native_session_edges')") is not None

    downgrade_to(db_config(), _BEFORE)
    assert await _schema(mcp_pool) == schema

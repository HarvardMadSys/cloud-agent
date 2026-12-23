"""The migration 0167: the foreign keys an erasure checks are indexed, the unused indexes gone."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from tests.support.db import db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0166_disconnected_mcp_secrets"
_REVISION = "0167_foreign_key_indexes"

#: Each indexed foreign key: the referencing table and its columns.
_CHECKED = {
    "idx_agent_memberships_fork_anchor": (
        "agent_thread_sandbox_memberships",
        ("forked_from_thread_id", "fork_anchor_job_id"),
    ),
    "idx_agent_session_forks_source_job": (
        "agent_session_forks",
        ("source_thread_id", "source_job_id"),
    ),
    "idx_agent_mcp_invocations_attempt": ("agent_mcp_invocations", ("attempt_id",)),
    "idx_agent_sandboxes_restore_attempt": ("agent_sandboxes", ("restore_attempt_id",)),
}


def _migration() -> Any:
    path = Path(REPO, "apps", "backend", "migrations", "versions", f"{_REVISION}.py")
    spec = importlib.util.spec_from_file_location("foreign_key_indexes", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _indexes(pool: Any) -> dict[str, str]:
    """Every valid index, by name."""
    rows = await pool.fetch(
        "SELECT c.relname, pg_get_indexdef(c.oid) AS definition FROM pg_index i "
        "JOIN pg_class c ON c.oid = i.indexrelid "
        "WHERE i.indisvalid AND c.relnamespace = current_schema()::regnamespace"
    )
    return {row["relname"]: row["definition"] for row in rows}


async def test_an_interrupted_index_build_is_finished_by_running_it_again(mcp_pool) -> None:
    """And the downgrade restores the very indexes the baseline made."""
    config = db_config()
    migration = _migration()
    after = await _indexes(mcp_pool)
    downgrade_to(config, _BEFORE)
    before = await _indexes(mcp_pool)
    assert set(after) - set(before) == set(migration.ADDED)
    assert set(before) - set(after) == set(migration.DROPPED)
    # What an interrupted run leaves: a name taken by another index, and one already gone.
    await mcp_pool.execute(
        "CREATE INDEX idx_agent_mcp_invocations_attempt ON agent_mcp_invocations (status)"
    )
    await mcp_pool.execute("DROP INDEX idx_agent_sandboxes_idle")
    apply_migrations(config)
    assert await _indexes(mcp_pool) == after


async def test_the_downgrade_restores_the_baselines_indexes(mcp_pool) -> None:
    """Their definitions are the baseline's own, character for character."""
    downgrade_to(db_config(), _BEFORE)
    restored = await _indexes(mcp_pool)
    parts = Path(REPO, "apps", "backend", "migrations", "versions", "baseline").glob("*.py")
    baseline = "\n".join(path.read_text(encoding="utf-8") for path in parts)
    for name, target in _migration().DROPPED.items():
        assert f"CREATE INDEX {name} ON {target}\n" in baseline
        assert name in restored


@pytest.mark.parametrize("name", sorted(_CHECKED))
async def test_a_foreign_key_check_can_use_its_index(job_pool, name) -> None:
    """The check PostgreSQL runs is an equality on the key, which a partial index answers."""
    table, columns = _CHECKED[name]
    where = " AND ".join(f"{column} = ${n}" for n, column in enumerate(columns, 1))
    values = [1] if columns[-1].endswith("attempt_id") else ["a", "b"]
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL enable_seqscan = off")
        plan = await conn.fetch(f"EXPLAIN SELECT 1 FROM {table} WHERE {where}", *values)
    assert name in "\n".join(row[0] for row in plan)

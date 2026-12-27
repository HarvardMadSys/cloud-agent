"""The migrations of named projects, 0185 and 0186, finish when they are run again.

Their tables and columns are committed before their indexes are built ``CONCURRENTLY``, so a
build that is interrupted leaves them in place with the revision not recorded.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _schema(pool: Any) -> set[tuple[str, str]]:
    """Every column, constraint and valid index, by the definition Postgres prints."""
    rows = await pool.fetch(
        """
        SELECT 'column ' || c.relname || '.' || a.attname AS name,
               format_type(a.atttypid, a.atttypmod) || ' ' || a.attnotnull::text AS definition
        FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
        WHERE c.relnamespace = current_schema()::regnamespace AND c.relkind = 'r'
          AND a.attnum > 0 AND NOT a.attisdropped
        UNION ALL
        SELECT 'constraint ' || conrelid::regclass || '.' || conname, pg_get_constraintdef(oid)
        FROM pg_constraint
        WHERE connamespace = current_schema()::regnamespace AND conrelid <> 0
        UNION ALL
        SELECT 'index ' || c.relname, pg_get_indexdef(c.oid)
        FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
        WHERE i.indisvalid AND c.relnamespace = current_schema()::regnamespace
        """
    )
    return {(row["name"], row["definition"]) for row in rows}


@pytest.mark.parametrize(
    ("before", "revision", "index"),
    [
        ("0184_residency_ends", "0185_multi_repo_projects", "idx_agent_threads_user_project"),
        (
            "0185_multi_repo_projects",
            "0186_project_env_and_memory",
            "uq_agent_environment_project",
        ),
    ],
)
async def test_an_interrupted_index_build_is_finished_by_running_it_again(
    mcp_pool: Any, before: str, revision: str, index: str
) -> None:
    config = db_config()
    downgrade_to(config, before)
    without = await _schema(mcp_pool)
    apply_migrations(config, revision)
    complete = await _schema(mcp_pool)

    # What an interrupted run leaves: the revision not recorded, an index that is not valid.
    await mcp_pool.execute("UPDATE alembic_version SET version_num = $1", before)
    await mcp_pool.execute(
        "UPDATE pg_index SET indisvalid = FALSE WHERE indexrelid = $1::text::regclass", index
    )
    assert await _schema(mcp_pool) != complete

    apply_migrations(config, revision)
    assert await _schema(mcp_pool) == complete
    downgrade_to(config, before)
    assert await _schema(mcp_pool) == without

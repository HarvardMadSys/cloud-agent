"""The migration 0206: an interrupted build is finished by running it again, and it goes back."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from tests.support.db import db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REVISION = "0206_given_up_indexes"


def _migration() -> Any:
    path = Path(REPO, "apps", "backend", "migrations", "versions", f"{_REVISION}.py")
    spec = importlib.util.spec_from_file_location("given_up_indexes", path)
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
    config, migration = db_config(), _migration()
    downgrade_to(config, _REVISION)
    after = await _indexes(mcp_pool)
    downgrade_to(config, migration.down_revision)
    before = await _indexes(mcp_pool)
    assert set(after) - set(before) == set(migration.INDEXES)
    assert set(before) <= set(after)
    # What an interrupted run leaves: a name taken by an index that is not the wanted one.
    await mcp_pool.execute("CREATE INDEX idx_agent_sandboxes_deletion_failed ON agent_jobs (id)")
    apply_migrations(config, _REVISION)
    assert await _indexes(mcp_pool) == after

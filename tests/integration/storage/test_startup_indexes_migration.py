"""The migration of the startups' indexes: run again after an interruption, and what they name."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from tests.support.db import db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0201_settings_revision_start"
_REVISION = "0202_startup_indexes"

_INDEXES_SQL = """
    SELECT c.relname, pg_get_indexdef(c.oid) AS definition FROM pg_index i
    JOIN pg_class c ON c.oid = i.indexrelid
    WHERE i.indisvalid AND c.relnamespace = current_schema()::regnamespace
"""

#: The columns that an index has, or its condition names.
_INDEXED_COLUMNS_SQL = """
    SELECT DISTINCT a.attname FROM pg_index i
    JOIN pg_attribute a ON a.attrelid = i.indrelid
    WHERE i.indrelid = 'agent_spans'::regclass AND (
        a.attnum = ANY(i.indkey)
        OR EXISTS (
            SELECT FROM pg_depend d
            WHERE d.objid = i.indexrelid AND d.classid = 'pg_class'::regclass
              AND d.refobjid = i.indrelid AND d.refclassid = 'pg_class'::regclass
              AND d.refobjsubid = a.attnum
        )
    )
"""


def _migration() -> Any:
    path = Path(REPO, "apps", "backend", "migrations", "versions", f"{_REVISION}.py")
    spec = importlib.util.spec_from_file_location("startup_indexes", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _indexes(pool: Any) -> dict[str, str]:
    """Every valid index, by name."""
    return {row["relname"]: row["definition"] for row in await pool.fetch(_INDEXES_SQL)}


async def test_an_interrupted_build_is_finished_by_running_it_again(mcp_pool) -> None:
    config = db_config()
    downgrade_to(config, _REVISION)
    after = await _indexes(mcp_pool)
    downgrade_to(config, _BEFORE)
    before = await _indexes(mcp_pool)
    assert set(after) - set(before) == set(_migration().INDEXES)
    assert set(before) <= set(after)
    # What an interrupted run leaves: a name that another index has.
    await mcp_pool.execute("CREATE INDEX idx_agent_spans_stage ON agent_spans (kind)")

    apply_migrations(config, _REVISION)

    assert await _indexes(mcp_pool) == after


async def test_no_index_of_the_spans_uses_a_column_that_changes(mcp_pool) -> None:
    """One would have every update of any span write to every index of the table.

    A span ends in an update of its state, its length and its facts, and its times can be measured
    again later.
    """
    rows = await mcp_pool.fetch(_INDEXED_COLUMNS_SQL)
    assert {row["attname"] for row in rows} == {"attempt_id", "no", "kind", "name"}

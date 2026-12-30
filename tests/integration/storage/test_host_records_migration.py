"""The migration that lets a host write its records, run again after its index build was cut off."""

from __future__ import annotations

import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REVISION, _BEFORE = "0210_host_records", "0209_chosen_companion"
_INDEX = "uq_agent_thread_messages_source"
_DEFINITION_SQL = f"""
    SELECT pg_get_indexdef(indexrelid) FROM pg_index
    WHERE indexrelid = to_regclass('{_INDEX}') AND indisvalid
"""


async def test_a_build_that_was_cut_off_is_done_by_running_it_again(mcp_pool) -> None:
    config = db_config()
    built = await mcp_pool.fetchval(_DEFINITION_SQL)
    assert "UNIQUE" in built
    downgrade_to(config, _BEFORE)
    try:
        assert await mcp_pool.fetchval(_DEFINITION_SQL) is None
        # What a build leaves that stopped half-way: the columns, and an index that is not valid.
        await mcp_pool.execute("ALTER TABLE agent_attempts ADD COLUMN uploads INTEGER")
        await mcp_pool.execute(
            "ALTER TABLE agent_thread_messages ADD COLUMN source_attempt_id BIGINT "
            "REFERENCES agent_attempts (id) ON DELETE SET NULL, ADD COLUMN source_span INTEGER"
        )
        await mcp_pool.execute(f"CREATE INDEX {_INDEX} ON agent_thread_messages (source_span)")
        await mcp_pool.execute(
            "UPDATE pg_index SET indisvalid = FALSE WHERE indexrelid = $1::text::regclass", _INDEX
        )
        apply_migrations(config, _REVISION)
        assert await mcp_pool.fetchval(_DEFINITION_SQL) == built
    finally:
        apply_migrations(config, "head")

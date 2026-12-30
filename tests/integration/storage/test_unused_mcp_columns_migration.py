"""The migration 0214: two MCP columns go, and a control plane that runs meanwhile serves on."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.db import db_config
from tests.support.mcp_connections import OWNER, connect
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0213_sign_up_domains_setting"
_REVISION = "0214_drop_unused_mcp_columns"
_DROPPED = {
    ("agent_mcp_connections", "request_timeout_s", "double precision", "YES", None),
    ("agent_mcp_capabilities", "support", "jsonb", "NO", "'{}'::jsonb"),
}


async def _columns(pool: asyncpg.Pool) -> set[tuple[Any, ...]]:
    rows = await pool.fetch(
        "SELECT table_name, column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_name LIKE 'agent_mcp_%'"
    )
    return {tuple(row) for row in rows}


async def test_the_columns_go_under_open_connections_and_come_back(
    upgrade_store: Storage, mcp_pool: asyncpg.Pool
) -> None:
    mcp = upgrade_store.mcp
    connection_id = (await connect(upgrade_store, OWNER))["id"]

    async def discover() -> int:
        return await mcp.save_mcp_capabilities(
            connection_id=connection_id,
            config_revision=1,
            protocol_version="2025-06-18",
            server_name="docs",
            server_version="1",
            tools=[{"name": "search"}],
            resources=[],
            resource_templates=[],
            prompts=[],
        )

    downgrade_to(db_config(), _BEFORE)
    before = await _columns(mcp_pool)
    assert before >= _DROPPED
    assert await discover()
    # Prepared on this pool's connections, as the control plane being replaced has them.
    connection = await mcp.get_mcp_connection(connection_id=connection_id)
    offered = await mcp.get_mcp_capabilities(connection_id=connection_id)
    assert offered.pop("support") is not None

    apply_migrations(db_config(), _REVISION)

    assert await _columns(mcp_pool) == before - _DROPPED
    assert await mcp.get_mcp_connection(connection_id=connection_id) == connection
    assert await mcp.get_mcp_capabilities(connection_id=connection_id) == offered
    assert await discover()

    downgrade_to(db_config(), _BEFORE)
    assert await _columns(mcp_pool) == before


async def test_applied_again_it_drops_what_a_missed_lock_left(
    upgrade_store: Storage, mcp_pool: asyncpg.Pool
) -> None:
    downgrade_to(db_config(), _BEFORE)
    before = await _columns(mcp_pool)
    async with mcp_pool.acquire() as conn, conn.transaction():
        await conn.execute("LOCK TABLE agent_mcp_capabilities IN ACCESS SHARE MODE")
        with pytest.raises(Exception, match="lock timeout"):
            apply_migrations(db_config(), _REVISION)

    apply_migrations(db_config(), _REVISION)

    assert await _columns(mcp_pool) == before - _DROPPED

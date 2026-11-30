"""``0121_drop_mcp_revocation`` against a real database.

It drops ``revocation_endpoint`` from both MCP tables and keeps every row and
every other column as they were. A downgrade adds the column back, empty.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0120_operator_model_budgets"
_THIS = "0121_drop_mcp_revocation"
_TABLES = ("agent_mcp_connections", "agent_mcp_oauth_flows")
_OWNER = "user-owner"
_REVOCATION = "https://auth.example.com/revoke"


async def _with_column(pool: asyncpg.Pool) -> set[str]:
    """The MCP tables that have the column."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_name = ANY($1::text[]) AND column_name = 'revocation_endpoint'",
            list(_TABLES),
        )
    return {row["table_name"] for row in rows}


async def _store_as_before(pool: asyncpg.Pool) -> tuple[int, str]:
    """A connection and its flow in progress, each with an endpoint, as 0120 stored them."""
    async with pool.acquire() as conn:
        connection_id = int(
            await conn.fetchval(
                """
                INSERT INTO agent_mcp_connections
                    (user_id, label, transport, location, url, auth_kind, auth_config,
                     status, token_endpoint, revocation_endpoint)
                VALUES ($1, 'Docs', 'streamable-http', 'remote', 'https://docs.example.com/mcp',
                        'none', '{}'::jsonb, 'active', 'https://auth.example.com/token', $2)
                RETURNING id
                """,
                _OWNER,
                _REVOCATION,
            )
        )
        await conn.execute(
            """
            INSERT INTO agent_mcp_oauth_flows
                (state_hash, user_id, connection_id, config_revision, authorization_epoch,
                 oauth_generation, code_verifier_ciphertext, client_id, issuer, resource,
                 redirect_uri, authorization_endpoint, token_endpoint, revocation_endpoint,
                 expires_at)
            VALUES ('state-hash', $1, $2, 1, 1, 1, 'sealed-verifier', 'client',
                    'https://auth.example.com', 'https://docs.example.com/mcp',
                    'https://agent.example.com/callback', 'https://auth.example.com/authorize',
                    'https://auth.example.com/token', $3, $4)
            """,
            _OWNER,
            connection_id,
            _REVOCATION,
            datetime.now(UTC) + timedelta(minutes=10),
        )
    return connection_id, "state-hash"


async def _rows(pool: asyncpg.Pool, connection_id: int) -> dict[str, dict[str, Any]]:
    """Both rows, every column but the dropped one."""
    async with pool.acquire() as conn:
        connection = await conn.fetchrow(
            "SELECT * FROM agent_mcp_connections WHERE id = $1", connection_id
        )
        flow = await conn.fetchrow(
            "SELECT * FROM agent_mcp_oauth_flows WHERE connection_id = $1", connection_id
        )
    assert connection is not None and flow is not None
    return {
        table: {key: value for key, value in dict(row).items() if key != "revocation_endpoint"}
        for table, row in zip(_TABLES, (connection, flow), strict=True)
    }


@pytest.mark.asyncio
async def test_the_column_goes_from_both_tables_and_every_row_stays(pool) -> None:
    config = _db_config()
    assert await _with_column(pool) == set()
    downgrade_to(config, _BEFORE)
    try:
        assert await _with_column(pool) == set(_TABLES)
        connection_id, _state = await _store_as_before(pool)
        before = await _rows(pool, connection_id)

        apply_migrations(config, _THIS)

        assert await _with_column(pool) == set()
        assert await _rows(pool, connection_id) == before
    finally:
        apply_migrations(config)


@pytest.mark.asyncio
async def test_a_downgrade_adds_the_column_back_empty(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        connection_id, state = await _store_as_before(pool)
        apply_migrations(config, _THIS)

        downgrade_to(config, _BEFORE)

        assert await _with_column(pool) == set(_TABLES)
        async with pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT revocation_endpoint FROM agent_mcp_connections WHERE id = $1",
                    connection_id,
                )
                is None
            )
            assert (
                await conn.fetchval(
                    "SELECT revocation_endpoint FROM agent_mcp_oauth_flows WHERE state_hash = $1",
                    state,
                )
                is None
            )
    finally:
        apply_migrations(config)
    assert await _with_column(pool) == set()

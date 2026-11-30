"""``0125_drop_operator_allowances`` against a real database.

It drops the provided models' retired request limits, budgets and access
answers, and the connections' retired choices. A connection, its prices and
what was used keep everything else. The downgrade puts every column, index and
table back, empty or at its default.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0124_drop_audit_rollout_trigger"
_THIS = "0125_drop_operator_allowances"
_ID = "oconn_" + "6" * 32
_TABLES = (
    "agent_operator_model_user_limits",
    "agent_operator_model_user_access",
    "agent_operator_user_budgets",
)
_COLUMNS = {
    "agent_operator_model_limits": {"user_daily_requests", "global_concurrency", "named_only"},
    "agent_operator_model_connections": {
        "default_model",
        "is_default",
        "end_user_header",
        "user_concurrency",
        "user_daily_budget_microusd",
    },
}
_INDEX = "uq_agent_operator_model_connections_default"


async def _retired(pool: asyncpg.Pool) -> tuple[set[str], dict[str, set[str]], bool]:
    """Which of the retired tables, columns and the unique default index stand."""
    async with pool.acquire() as conn:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])", list(_TABLES)
        )
        columns = await conn.fetch(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ANY($1::text[])",
            list(_COLUMNS),
        )
        index = await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", _INDEX)
    found: dict[str, set[str]] = {table: set() for table in _COLUMNS}
    for row in columns:
        if row["column_name"] in _COLUMNS[row["table_name"]]:
            found[row["table_name"]].add(row["column_name"])
    return {row["tablename"] for row in tables}, found, index


async def _clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        for table in (
            "agent_operator_model_usage",
            "agent_operator_model_limits",
            "agent_operator_model_connections",
        ):
            await conn.execute(f"DELETE FROM {table}")


@pytest.mark.asyncio
async def test_what_was_retired_goes_and_the_rest_stays(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        assert await _retired(pool) == (set(_TABLES), _COLUMNS, True)
        async with pool.acquire() as conn:
            # As an earlier release left them: a default model, limits and budgets.
            await conn.execute(
                """
                INSERT INTO agent_operator_model_connections
                    (id, name, base_url, models, api_key_ciphertext, default_model,
                     is_default, end_user_header, user_concurrency, user_daily_budget_microusd)
                VALUES ($1, 'Provider', 'https://provider.example/v1', ARRAY['m1'],
                        'ciphertext', 'm1', TRUE, 'X-End-User', 8, 5000000)
                """,
                _ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_limits (operator_connection_id, model, "
                "input_price, output_price, user_daily_requests, global_concurrency, named_only) "
                "VALUES ($1, 'm1', 2800000, 8800000, 0, 4, TRUE)",
                _ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_user_limits "
                "(operator_connection_id, user_id, model, daily_requests) "
                "VALUES ($1, 'u-1', 'm1', 5)",
                _ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_user_access "
                "(operator_connection_id, user_id, model, offered) VALUES ($1, 'u-1', 'm1', TRUE)",
                _ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_user_budgets "
                "(operator_connection_id, user_id, daily_budget_microusd) VALUES ($1, 'u-1', 5)",
                _ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_usage "
                "(operator_connection_id, user_id, model, day, requests, cost_microusd) "
                "VALUES ($1, 'u-1', 'm1', CURRENT_DATE, 3, 1200)",
                _ID,
            )

        apply_migrations(config, _THIS)

        assert await _retired(pool) == (set(), {table: set() for table in _COLUMNS}, False)
        async with pool.acquire() as conn:
            connection = await conn.fetchrow(
                "SELECT name, base_url, models, api_key_ciphertext, enabled "
                "FROM agent_operator_model_connections WHERE id = $1",
                _ID,
            )
            prices = await conn.fetchrow(
                "SELECT input_price, output_price FROM agent_operator_model_limits "
                "WHERE operator_connection_id = $1",
                _ID,
            )
            usage = await conn.fetchrow(
                "SELECT user_id, requests, cost_microusd FROM agent_operator_model_usage "
                "WHERE operator_connection_id = $1",
                _ID,
            )
        assert tuple(connection) == (
            "Provider",
            "https://provider.example/v1",
            ["m1"],
            "ciphertext",
            False,
        )
        assert tuple(prices) == (2_800_000, 8_800_000)
        assert tuple(usage) == ("u-1", 3, 1200)
    finally:
        apply_migrations(config)
        await _clean_up(pool)


@pytest.mark.asyncio
async def test_a_downgrade_puts_everything_back_empty_or_at_its_default(pool) -> None:
    config = _db_config()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_operator_model_connections
                (id, name, base_url, models, api_key_ciphertext)
            VALUES ($1, 'Provider', 'https://provider.example/v1', ARRAY['m1'], 'ciphertext')
            """,
            _ID,
        )
        await conn.execute(
            "INSERT INTO agent_operator_model_limits "
            "(operator_connection_id, model, input_price, output_price) "
            "VALUES ($1, 'm1', 1, 2)",
            _ID,
        )
    downgrade_to(config, _BEFORE)
    try:
        assert await _retired(pool) == (set(_TABLES), _COLUMNS, True)
        async with pool.acquire() as conn:
            connection = await conn.fetchrow(
                "SELECT default_model, is_default, end_user_header, user_concurrency, "
                "user_daily_budget_microusd FROM agent_operator_model_connections WHERE id = $1",
                _ID,
            )
            limits = await conn.fetchrow(
                "SELECT user_daily_requests, global_concurrency, named_only "
                "FROM agent_operator_model_limits WHERE operator_connection_id = $1",
                _ID,
            )
            for table in _TABLES:
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 0, table
        assert tuple(connection) == (None, False, None, 4, None)
        assert tuple(limits) == (None, None, False)
    finally:
        apply_migrations(config)
        await _clean_up(pool)

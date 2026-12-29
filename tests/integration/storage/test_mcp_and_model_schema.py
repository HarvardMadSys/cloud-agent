"""MCP connections and provided models against Postgres: what the schema refuses and indexes."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from tests.support.attempt_ledger import read_events
from tests.support.db import db_config

from cloud_agent.schemas.admin_observability import RunFilters
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.admin.runs import PostgresAdminRunQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


_OPERATOR_MODELS_ID = "oconn_" + "9" * 32


@pytest.mark.asyncio
async def test_operator_models_the_schema_holds_what_no_flow_may_write(job_pool) -> None:
    insert = """
        INSERT INTO agent_operator_model_connections
            (id, name, base_url, models, api_key_ciphertext, enabled, deleted_at)
        VALUES ($1, $2, 'https://provider.example/v1', ARRAY['m1'], $3, $4, $5)
    """
    async with job_pool.acquire() as conn:
        # An owner connection's id, a live connection without a key, an enabled tombstone.
        for values in (
            ("mconn_" + "9" * 32, "A", "ciphertext", False, None),
            (_OPERATOR_MODELS_ID, "A", None, False, None),
        ):
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(insert, *values)
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(insert.replace("$5", "NOW()"), _OPERATOR_MODELS_ID, "A", None, True)
        # Two live connections of one name.
        async with conn.transaction():
            await conn.execute(insert, _OPERATOR_MODELS_ID, "Provider", "ciphertext", False, None)
            with pytest.raises(asyncpg.UniqueViolationError):
                async with conn.transaction():
                    await conn.execute(
                        insert, "oconn_" + "8" * 32, "PROVIDER", "ciphertext", False, None
                    )
            await conn.execute(
                "DELETE FROM agent_operator_model_connections WHERE id = $1", _OPERATOR_MODELS_ID
            )


_OPERATOR_MODEL_BUDGETS_ID = "oconn_" + "7" * 32


async def _connection(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        INSERT INTO agent_operator_model_connections
            (id, name, base_url, models, api_key_ciphertext)
        VALUES ($1, 'Provider', 'https://provider.example/v1',
                ARRAY['open', 'named', 'unlimited'], 'ciphertext')
        """,
        _OPERATOR_MODEL_BUDGETS_ID,
    )


class _Undo(Exception):
    """Raised to roll back what the schema test wrote."""


@pytest.mark.asyncio
async def test_operator_model_budgets_the_schema_holds_what_no_flow_may_write(job_pool) -> None:
    with pytest.raises(_Undo):
        await _write_what_the_schema_refuses(job_pool)


async def _write_what_the_schema_refuses(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await _connection(conn)

        async def refused(statement: str, *args: object) -> None:
            with pytest.raises(asyncpg.CheckViolationError):
                async with conn.transaction():
                    await conn.execute(statement, *args)

        price = (
            "INSERT INTO agent_operator_model_limits "
            "(operator_connection_id, model, input_price, output_price, {column}) "
            "VALUES ($1, 'open', $2, $3, $4)"
        )
        await refused(
            price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, -1, 0, None
        )
        await refused(
            price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, 0, -1, None
        )
        # A cache price is a price or absent: zero would read as free.
        await refused(price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, 1, 1, 0)
        await refused(price.format(column="cache_write_price"), _OPERATOR_MODEL_BUDGETS_ID, 1, 1, 0)
        # A model may be free.
        await conn.execute(
            price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, 0, 0, None
        )
        for column in ("cost_microusd", "input_tokens", "output_tokens", "estimated_requests"):
            await refused(
                "INSERT INTO agent_operator_model_usage "
                f"(operator_connection_id, user_id, model, day, {column}) "
                "VALUES ($1, 'u', 'open', CURRENT_DATE, -1)",
                _OPERATOR_MODEL_BUDGETS_ID,
            )
        # Nothing of this is left for another test: the transaction is undone.
        raise _Undo


_TOOL_COUNTS_OWNER = "user-history"
#: Enough history that reading all of it is the plan to avoid: one turn per
#: conversation, one a minute, each with its events.
_THREADS = 300
_EVENTS = 40
#: Every fourth event is a tool call.
_TOOL_CALLS = _EVENTS // 4


async def _seed(pool: asyncpg.Pool, *, threads: int, events: int) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_hist_' || g, $2, 'example-org/example-repo',
                   'history', 'fallback', NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            threads,
            _TOOL_COUNTS_OWNER,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no, created_at, updated_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, $2, 1, 'p',
                   'claude-code', 'glm-5.1', 'succeeded', 1,
                   NOW() - make_interval(mins => g), NOW()
            FROM generate_series(1, $1) g
            """,
            threads,
            _TOOL_COUNTS_OWNER,
        )
        await conn.execute(
            """
            INSERT INTO agent_attempts
                (job_id, thread_id, attempt_no, lease_owner, lease_generation,
                 lease_expires_at, status, finished_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, 1, 'runner', 1,
                   NOW(), 'finished', NOW()
            FROM generate_series(1, $1) g
            """,
            threads,
        )
        await conn.execute(
            """
            INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
            SELECT a.job_id, a.id, s,
                   CASE WHEN s % 4 = 0 THEN 'tool_use' ELSE 'message' END,
                   jsonb_build_object('text', 'event ' || s)
            FROM agent_attempts a CROSS JOIN generate_series(1, $1) s
            WHERE a.job_id LIKE 'ajob_hist_%'
            ORDER BY s, a.id
            """,
            events,
        )
    await read_events(Storage(pool))
    tables = ("threads", "jobs", "job_events", "attempts", "spans", "attempt_totals")
    async with pool.acquire() as conn:
        for table in tables:
            await conn.execute(f"ANALYZE agent_{table}")


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def _plan(pool: asyncpg.Pool, statement: Any) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
    return _plan_nodes(json.loads(plan)[0]["Plan"])


def _rows_read(nodes: list[dict[str, Any]], table: str) -> int:
    return sum(
        (
            node["Actual Rows"]
            + node.get("Rows Removed by Filter", 0)
            + node.get("Rows Removed by Index Recheck", 0)
        )
        * node["Actual Loops"]
        for node in nodes
        if node.get("Relation Name") == table
    )


async def _capturing_pool() -> tuple[asyncpg.Pool, list[Any]]:
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, init=capture_queries)
    return reading, captured


@pytest.mark.asyncio
async def test_admin_runs_say_how_many_tool_calls_without_reading_all_events_or_spans(job_pool):
    """Of an attempt that is over they are in its totals. Its own span has what was measured.

    Its newest event says whether its log, and with it the totals, is whole.
    """
    await _seed(job_pool, threads=_THREADS, events=_EVENTS)
    reading, captured = await _capturing_pool()
    now = datetime.now(UTC)
    try:
        page = await PostgresAdminRunQueries(reading).list_runs(
            filters=RunFilters(), since=now - timedelta(days=1), until=now, cursor=None, limit=50
        )
    finally:
        await reading.close()
    assert len(page.runs) == 50 and page.next_cursor is not None
    assert {run.tool_calls for run in page.runs} == {_TOOL_CALLS}

    (runs,) = [item for item in captured if "ORDER BY j.created_at DESC, j.id DESC" in item.query]
    nodes = await _plan(job_pool, runs)
    # The page reads one row more than it returns, to know there is another.
    assert _rows_read(nodes, "agent_job_events") <= len(page.runs) + 1
    assert _rows_read(nodes, "agent_spans") <= len(page.runs) + 1

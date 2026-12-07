"""MCP connections and provided models against Postgres: what the schema refuses and indexes.

What the provided-model tables refuse whatever a flow writes, and the
indexes MCP history pages and the Admin runs list read through.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from tests.support.db import db_config

from cloud_agent.schemas.admin_observability import RunFilters
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.admin.runs import PostgresAdminRunQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


# ── Provided model connections ────────────────────────────────────────
# The table refuses what no flow may write.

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


# ── Provided model budgets ────────────────────────────────────────────
# The budget columns and tables refuse what no flow may write.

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


# ── MCP history and tool counts ───────────────────────────────────────
# MCP history pages and the admin runs list's tool counts read through indexes.
#
# Nothing indexed an MCP call by its job or its conversation, so every history
# page scanned the whole invocation table. The admin runs list counted each
# turn's tool calls by reading every event of the turn, because no index held
# the event type. The plan checks run the statements the repositories actually
# send, captured on the wire, and count the rows each plan reads, so a later
# edit that stops an index from serving them fails here.

_JOB_PAGE = "idx_agent_mcp_invocations_job_page"
_THREAD_PAGE = "idx_agent_mcp_invocations_thread_page"
_TOOL_USE = "idx_agent_job_events_tool_use"
_MCP_HISTORY_TOOL_COUNTS_OWNER = "user-history"
#: Enough history that reading all of it is the plan to avoid: one turn per
#: conversation, one a minute, each with its held calls and its events.
_THREADS = 300
_CALLS = 20
_EVENTS = 40
#: Every fourth event is a tool call.
_TOOL_CALLS = _EVENTS // 4


async def _seed(
    pool: asyncpg.Pool, store: Storage, *, threads: int, calls: int, events: int
) -> None:
    """``threads`` one-turn conversations of one owner, newest first a minute apart.

    Each turn has one finished attempt, ``calls`` held MCP calls and
    ``events`` events, every fourth of them a tool call.
    """
    connection = await store.mcp.create_mcp_connection(
        user_id=_MCP_HISTORY_TOOL_COUNTS_OWNER,
        label="History",
        transport="streamable-http",
        location="remote",
        url="https://history.example.com/mcp",
        launch_spec=None,
        auth_kind="none",
        auth_config={},
    )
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
            _MCP_HISTORY_TOOL_COUNTS_OWNER,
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
            _MCP_HISTORY_TOOL_COUNTS_OWNER,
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
            INSERT INTO agent_mcp_invocations
                (job_id, lease_generation, thread_id, connection_id, capability_name,
                 capability_kind, arguments_digest, status, config_revision,
                 authorization_epoch, capability_revision, policy_revision, expires_at)
            SELECT 'ajob_hist_' || g, 0, 'athr_hist_' || g, $3, 'get_issue',
                   'tool', 'digest-' || s, 'completed', $4, $5, $6, 1,
                   NOW() + interval '10 minutes'
            FROM generate_series(1, $1) g CROSS JOIN generate_series(1, $2) s
            ORDER BY s, g
            """,
            threads,
            calls,
            int(connection["id"]),
            int(connection["config_revision"]),
            int(connection["authorization_epoch"]),
            int(connection["capability_revision"]),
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
        for table in ("agent_threads", "agent_jobs", "agent_mcp_invocations", "agent_job_events"):
            await conn.execute(f"ANALYZE {table}")


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def _plan(pool: asyncpg.Pool, statement: Any) -> list[dict[str, Any]]:
    """The executed plan of one captured statement, with its arguments."""
    async with pool.acquire() as conn:
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
    return _plan_nodes(json.loads(plan)[0]["Plan"])


def _rows_read(nodes: list[dict[str, Any]], table: str) -> int:
    """Rows the plan read from ``table``, kept or filtered out, across all loops."""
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


def _index_names(nodes: list[dict[str, Any]]) -> set[str]:
    return {node["Index Name"] for node in nodes if "Index Name" in node}


async def _capturing_pool() -> tuple[asyncpg.Pool, list[Any]]:
    """A one-connection pool that records every statement it sends."""
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, init=capture_queries)
    return reading, captured


@pytest.mark.asyncio
async def test_mcp_history_pages_read_only_their_own_calls(job_pool, job_store):
    """A job's page and a conversation's page each read their calls and nothing else."""
    await _seed(job_pool, job_store, threads=_THREADS, calls=_CALLS, events=4)
    reading, captured = await _capturing_pool()
    try:
        mcp = Storage(reading).mcp
        by_job = await mcp.list_mcp_invocations(
            user_id=_MCP_HISTORY_TOOL_COUNTS_OWNER, job_id="ajob_hist_7", limit=51
        )
        by_thread = await mcp.list_mcp_invocations(
            user_id=_MCP_HISTORY_TOOL_COUNTS_OWNER, thread_id="athr_hist_9", limit=51
        )
    finally:
        await reading.close()
    assert len(by_job) == _CALLS and {row["job_id"] for row in by_job} == {"ajob_hist_7"}
    assert len(by_thread) == _CALLS and {row["thread_id"] for row in by_thread} == {"athr_hist_9"}
    assert [row["id"] for row in by_job] == sorted((row["id"] for row in by_job), reverse=True)

    (job_page,) = [item for item in captured if "job_id = $2" in item.query]
    (thread_page,) = [item for item in captured if "thread_id = $2" in item.query]
    for statement, index in ((job_page, _JOB_PAGE), (thread_page, _THREAD_PAGE)):
        nodes = await _plan(job_pool, statement)
        read = _rows_read(nodes, "agent_mcp_invocations")
        assert read <= _CALLS, f"read {read} calls to page {_CALLS}"
        assert index in _index_names(nodes), sorted(_index_names(nodes))


@pytest.mark.asyncio
async def test_admin_runs_count_tool_calls_without_reading_other_events(job_pool, job_store):
    """Each listed turn's tool calls are counted from the partial index alone."""
    await _seed(job_pool, job_store, threads=_THREADS, calls=1, events=_EVENTS)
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
    read = _rows_read(nodes, "agent_job_events")
    # The page reads one row more than it returns, to know there is another.
    listed = len(page.runs) + 1
    assert read <= listed * _TOOL_CALLS, f"read {read} events to count {listed} turns"
    assert _TOOL_USE in _index_names(nodes), sorted(_index_names(nodes))

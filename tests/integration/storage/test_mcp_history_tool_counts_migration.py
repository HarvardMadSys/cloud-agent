"""MCP history pages and the admin runs list's tool counts read through indexes.

Nothing indexed an MCP call by its job or its conversation, so every history
page scanned the whole invocation table. The admin runs list counted each
turn's tool calls by reading every event of the turn, because no index held
the event type. The plan checks run the statements the repositories actually
send, captured on the wire, and count the rows each plan reads, so a later
edit that stops an index from serving them fails here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from tests.integration.storage.test_agent_job_store import pool as pool, store as store
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to

from cloud_agent.schemas.admin_observability import RunFilters
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.admin.runs import PostgresAdminRunQueries

pytestmark = pytest.mark.dbtest

_BEFORE = "0120_operator_model_budgets"
_THIS = "0121_mcp_history_tool_counts"
_JOB_PAGE = "idx_agent_mcp_invocations_job_page"
_THREAD_PAGE = "idx_agent_mcp_invocations_thread_page"
_TOOL_USE = "idx_agent_job_events_tool_use"
#: Each index, the table it is on, and how its definition ends.
_INDEXES = {
    _JOB_PAGE: ("agent_mcp_invocations", "USING btree (job_id, id)"),
    _THREAD_PAGE: ("agent_mcp_invocations", "USING btree (thread_id, id)"),
    _TOOL_USE: ("agent_job_events", "USING btree (job_id) WHERE (event_type = 'tool_use'::text)"),
}
_OWNER = "user-history"
#: Enough history that reading all of it is the plan to avoid: one turn per
#: conversation, one a minute, each with its held calls and its events.
_THREADS = 300
_CALLS = 20
_EVENTS = 40
#: Every fourth event is a tool call.
_TOOL_CALLS = _EVENTS // 4


def test_the_revision_extends_the_one_migration_line() -> None:
    script = ScriptDirectory.from_config(Config(toml_file=str(REPO / "pyproject.toml")))
    assert script.get_revision(_THIS).down_revision == _BEFORE
    assert script.get_heads() == [_THIS]


async def _index(pool: asyncpg.Pool, name: str) -> asyncpg.Record | None:
    """Whether the index exists, its table, whether it is valid, and what it covers."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT i.indrelid::regclass::text AS table_name, i.indisvalid, "
            "pg_get_indexdef(i.indexrelid) AS definition "
            "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
            name,
        )


async def _seed(
    pool: asyncpg.Pool, store: Storage, *, threads: int, calls: int, events: int
) -> None:
    """``threads`` one-turn conversations of one owner, newest first a minute apart.

    Each turn has one finished attempt, ``calls`` held MCP calls and
    ``events`` events, every fourth of them a tool call.
    """
    connection = await store.mcp.create_mcp_connection(
        user_id=_OWNER,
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
            _OWNER,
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
            _OWNER,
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


@pytest.mark.asyncio
async def test_interrupted_builds_are_replaced_and_a_downgrade_drops_them(pool, store):
    """A failed concurrent build leaves an invalid index; the upgrade rebuilds it.

    ``IF NOT EXISTS`` would have kept the broken one, which the planner never
    uses, so the upgrade would have reported success over an index that does
    nothing.
    """
    config = _db_config()
    try:
        # Seed while the current store matches the current schema. The rows
        # survive the downgrade, which changes none.
        await _seed(pool, store, threads=1, calls=2, events=8)
        downgrade_to(config, _BEFORE)
        for name in _INDEXES:
            assert await _index(pool, name) is None, name
        # One turn's two calls and two tool calls fail a unique build part-way,
        # which is how an interrupted ``CONCURRENTLY`` build leaves its index.
        async with pool.acquire() as conn:
            for name, column in (
                (_JOB_PAGE, "agent_mcp_invocations (job_id)"),
                (_THREAD_PAGE, "agent_mcp_invocations (thread_id)"),
                (_TOOL_USE, "agent_job_events (job_id)"),
            ):
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON {column}")
                leftover = await _index(pool, name)
                assert leftover is not None and leftover["indisvalid"] is False, name

        apply_migrations(config, _THIS)

        for name, (table, ending) in _INDEXES.items():
            built = await _index(pool, name)
            assert built is not None and built["indisvalid"] is True, name
            assert built["table_name"] == table
            assert built["definition"].endswith(ending), built["definition"]

        downgrade_to(config, _BEFORE)
        for name in _INDEXES:
            assert await _index(pool, name) is None, name
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT count(*) FROM agent_mcp_invocations") == 2
            assert await conn.fetchval("SELECT count(*) FROM agent_job_events") == 8
    finally:
        apply_migrations(config)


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

    reading = await asyncpg.create_pool(
        **_db_config(), min_size=1, max_size=1, init=capture_queries
    )
    return reading, captured


@pytest.mark.asyncio
async def test_mcp_history_pages_read_only_their_own_calls(pool, store):
    """A job's page and a conversation's page each read their calls and nothing else."""
    await _seed(pool, store, threads=_THREADS, calls=_CALLS, events=4)
    reading, captured = await _capturing_pool()
    try:
        mcp = Storage(reading).mcp
        by_job = await mcp.list_mcp_invocations(user_id=_OWNER, job_id="ajob_hist_7", limit=51)
        by_thread = await mcp.list_mcp_invocations(
            user_id=_OWNER, thread_id="athr_hist_9", limit=51
        )
    finally:
        await reading.close()
    assert len(by_job) == _CALLS and {row["job_id"] for row in by_job} == {"ajob_hist_7"}
    assert len(by_thread) == _CALLS and {row["thread_id"] for row in by_thread} == {"athr_hist_9"}
    assert [row["id"] for row in by_job] == sorted((row["id"] for row in by_job), reverse=True)

    (job_page,) = [item for item in captured if "job_id = $2" in item.query]
    (thread_page,) = [item for item in captured if "thread_id = $2" in item.query]
    for statement, index in ((job_page, _JOB_PAGE), (thread_page, _THREAD_PAGE)):
        nodes = await _plan(pool, statement)
        read = _rows_read(nodes, "agent_mcp_invocations")
        assert read <= _CALLS, f"read {read} calls to page {_CALLS}"
        assert index in _index_names(nodes), sorted(_index_names(nodes))


@pytest.mark.asyncio
async def test_admin_runs_count_tool_calls_without_reading_other_events(pool, store):
    """Each listed turn's tool calls are counted from the partial index alone."""
    await _seed(pool, store, threads=_THREADS, calls=1, events=_EVENTS)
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
    nodes = await _plan(pool, runs)
    read = _rows_read(nodes, "agent_job_events")
    # The page reads one row more than it returns, to know there is another.
    listed = len(page.runs) + 1
    assert read <= listed * _TOOL_CALLS, f"read {read} events to count {listed} turns"
    assert _TOOL_USE in _index_names(nodes), sorted(_index_names(nodes))

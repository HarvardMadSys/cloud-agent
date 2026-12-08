"""The conversation schema against Postgres: what it refuses and what it indexes.

What the pending-message queue refuses, and the indexes the Admin listings
and the terminal-resume replay read through, checked with the statements
the repositories send.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from tests.support.agent_jobs import (
    create_job as _create_job,
)
from tests.support.db import db_config

from cloud_agent.schemas.admin_observability import RunFilters
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.admin.runs import PostgresAdminRunQueries
from cloud_agent.storage.repositories.admin.usage import PostgresAdminUsageQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

# Each test keeps the fixtures it was written against. The storage conftest
# says what each one sets up.


# ── Shared by more than one section's tests ───────────────────────────

#: Enough history that reading all of it is the plan to avoid, one turn a minute.
_TURNS = 5000


# ── The pending-message queue ─────────────────────────────────────────
# The queue refuses a row it cannot represent.


async def test_the_schema_refuses_what_the_queue_cannot_represent(upgrade_store):
    job = await _create_job(upgrade_store)
    config = db_config()
    conn = await asyncpg.connect(**config)
    try:
        refused = [
            # A state the queue does not have.
            (
                "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
                "VALUES ('apmsg_bad', $1, $2, 'delivered', 'x')"
            ),
            # An empty message.
            (
                "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
                "VALUES ('apmsg_bad', $1, $2, 'queued', '')"
            ),
            # A key without the fingerprint that says what it named.
            (
                "INSERT INTO agent_pending_messages "
                "(id, thread_id, user_id, state, prompt, client_request_id) "
                "VALUES ('apmsg_bad', $1, $2, 'queued', 'x', 'key-1')"
            ),
            # A pause reason nothing writes.
            (
                "UPDATE agent_threads SET queue_paused_reason = 'unknown' "
                "WHERE id = $1 AND user_id = $2"
            ),
        ]
        for statement in refused:
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(statement, job["thread_id"], job["user_id"])
        # A reply is never a message the owner sent into the turn.
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_thread_messages (thread_id, job_id, role, content, mid_turn) "
                "VALUES ($1, $2, 'assistant', 'x', TRUE)",
                job["thread_id"],
                job["id"],
            )
        # One prompt per turn, as before; a message sent into the running turn
        # is another user row of the same job, and there may be several.
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO agent_thread_messages (thread_id, job_id, role, content) "
                "VALUES ($1, $2, 'user', 'a second prompt')",
                job["thread_id"],
                job["id"],
            )
        for text in ("also check the docs", "and the changelog"):
            await conn.execute(
                "INSERT INTO agent_thread_messages (thread_id, job_id, role, content, mid_turn) "
                "VALUES ($1, $2, 'user', $3, TRUE)",
                job["thread_id"],
                job["id"],
                text,
            )
        # One key per owner, across every conversation they have.
        await conn.execute(
            "INSERT INTO agent_pending_messages "
            "(id, thread_id, user_id, state, prompt, client_request_id, "
            " client_request_fingerprint) "
            "VALUES ('apmsg_key', $1, $2, 'queued', 'x', 'key-1', 'fp')",
            job["thread_id"],
            job["user_id"],
        )
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO agent_pending_messages "
                "(id, thread_id, user_id, state, prompt, client_request_id, "
                " client_request_fingerprint) "
                "VALUES ('apmsg_key2', $1, $2, 'queued', 'y', 'key-1', 'fp2')",
                job["thread_id"],
                job["user_id"],
            )
    finally:
        await conn.close()


# ── The Admin job listing index ───────────────────────────────────────
# The admin listings read every owner's turns in creation order through an index.
#
# Without one, a listing with no owner filter scanned and sorted the whole job
# history on every page, under the admin reads' 5 s statement timeout. The plan
# checks run the statements the admin queries actually send, captured on the
# wire, so a later edit that stops the index from serving them fails here.

_ADMIN_JOB_LISTING_INDEX = "idx_agent_jobs_created"


async def _admin_job_listing_index_seed_history(pool) -> None:
    """``_TURNS`` single-turn conversations across many owners, one a minute."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_hist_' || g, 'user-' || (g % 50), 'example-org/example-repo',
                   'history', 'fallback', NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            _TURNS,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no, created_at, updated_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, 'user-' || (g % 50), 1, 'p',
                   'claude-code', 'glm-5.1', 'succeeded', 1,
                   NOW() - make_interval(mins => g), NOW()
            FROM generate_series(1, $1) g
            """,
            _TURNS,
        )
        await conn.execute("ANALYZE agent_threads")
        await conn.execute("ANALYZE agent_jobs")


async def _plan(pool, statement: Any) -> str:
    """The plan PostgreSQL chooses for one captured statement and its arguments."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"EXPLAIN {statement.query}", *statement.args)
    return "\n".join(row[0] for row in rows)


async def test_the_admin_listings_read_the_window_through_the_index(job_store, job_pool):
    """Newest-first runs and the oldest-first usage cohort both walk the index."""
    await _admin_job_listing_index_seed_history(job_pool)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    listing_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    now = datetime.now(UTC)
    since = now - timedelta(days=1)
    try:
        page = await PostgresAdminRunQueries(listing_pool).list_runs(
            filters=RunFilters(), since=since, until=now, cursor=None, limit=50
        )
        cohort, _ = await PostgresAdminUsageQueries(listing_pool).selection(
            since=since,
            until=now,
            user_id=None,
            model=None,
            runtime=None,
            repo=None,
            max_runs=_TURNS,
            max_attempts=_TURNS,
        )
    finally:
        await listing_pool.close()
    async with job_pool.acquire() as conn:
        in_window = await conn.fetchval(
            "SELECT count(*) FROM agent_jobs WHERE created_at >= $1 AND created_at < $2",
            since,
            now,
        )
    assert 50 < in_window < _TURNS
    assert len(page.runs) == 50 and page.next_cursor is not None
    assert len(cohort) == in_window

    (runs,) = [item for item in captured if "ORDER BY j.created_at DESC, j.id DESC" in item.query]
    (usage,) = [
        item
        for item in captured
        if "ORDER BY j.created_at, j.id" in item.query and "attempt_no" not in item.query
    ]
    for statement in (runs, usage):
        plan = await _plan(job_pool, statement)
        assert _ADMIN_JOB_LISTING_INDEX in plan, plan
        assert "Seq Scan on agent_jobs" not in plan, plan


# ── The terminal-resume index ─────────────────────────────────────────
# The terminal-resume replay finds its few marked turns through an index.
#
# Every maintenance pass, every thirty seconds, asks for the settled turns whose
# terminals still wait to be resumed. Nothing indexed the marker, so each pass
# read the whole job history to find a handful of rows. The plan check runs the
# statement the replay actually sends, captured on the wire, so a later edit
# that stops the index from serving it fails here.

#: Settled turns still waiting for their terminals, oldest first.
_MARKED = ["ajob_hist_4000", "ajob_hist_2000", "ajob_hist_10"]


async def _terminal_resume_index_seed_history(pool) -> None:
    """``_TURNS`` settled single-turn conversations; ``_MARKED`` still wait to resume."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_hist_' || g, 'user-' || (g % 50), 'example-org/example-repo',
                   'history', 'fallback', NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            _TURNS,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no, terminal_resume_pending, created_at, updated_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, 'user-' || (g % 50), 1, 'p',
                   'claude-code', 'glm-5.1', 'succeeded', 1,
                   ('ajob_hist_' || g) = ANY($2::text[]),
                   NOW() - make_interval(mins => g), NOW() - make_interval(mins => g)
            FROM generate_series(1, $1) g
            """,
            _TURNS,
            _MARKED,
        )
        await conn.execute("ANALYZE agent_jobs")


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def test_the_resume_replay_reads_only_the_marked_turns(job_store, job_pool):
    """The replay walks the marked turns oldest first, and reads nothing else."""
    await _terminal_resume_index_seed_history(job_pool)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    replay_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    try:
        sandbox = Storage(replay_pool).sandbox
        pending = [row["id"] for row in await sandbox.terminal_resume_page()]
    finally:
        await replay_pool.close()
    assert pending == _MARKED

    (statement,) = [item for item in captured if "terminal_resume_pending" in item.query]
    async with job_pool.acquire() as conn:
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
    read = sum(
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"]
        for node in _plan_nodes(json.loads(plan)[0]["Plan"])
        if node.get("Relation Name") == "agent_jobs"
    )
    assert read <= len(_MARKED), f"read {read} turns to find {len(_MARKED)}"

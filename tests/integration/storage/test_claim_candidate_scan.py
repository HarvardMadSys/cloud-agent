"""A claim reads only the sandbox, the attempts and the events that it needs."""

from __future__ import annotations

import json
from typing import Any

import asyncpg
import pytest
from tests.support.agent_jobs import (
    as_released_by,
    claim_job as _claim,
    create_job,
    expire_attempt,
)
from tests.support.db import db_config

from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: Follow-ups queued for groups that live on another host.
_HELD = 40


async def _queue_follow_ups_elsewhere(pool: Any, count: int) -> None:
    """``count`` chats whose second turn waits for the host that holds their group."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_held_' || g, 'user-held', 'example-org/example-repo',
                   'held', 'fallback', NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, parent_job_id, turn_no, native_turn_no,
                 task_prompt, runtime, model, state, created_at)
            SELECT 'ajob_held_' || g || '_' || turn, 'athr_held_' || g, 'user-held',
                   CASE WHEN turn = 2 THEN 'ajob_held_' || g || '_1' END, turn,
                   CASE WHEN turn = 1 THEN 1 END, 'p', 'claude-code', 'glm-5.1',
                   CASE WHEN turn = 1 THEN 'succeeded' ELSE 'queued' END,
                   NOW() - make_interval(mins => 2 * ($1 - g) + 2 - turn)
            FROM generate_series(1, $1) g CROSS JOIN generate_series(1, 2) turn
            """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_sandboxes
                (id, user_id, origin_thread_id, host, container_id, container_name,
                 runtime_id, execution_profile, state)
            SELECT 'asbx_held_' || g, 'user-held', 'athr_held_' || g, 'other-runner',
                   'ctr_held_' || g, 'held-' || g, 'claude-code', 'trusted-v1', 'stopped'
            FROM generate_series(1, $1) g
            """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_thread_sandbox_memberships
                (thread_id, user_id, sandbox_id, native_session_id, native_state,
                 context_status, last_settled_job_id)
            SELECT 'athr_held_' || g, 'user-held', 'asbx_held_' || g, 'native-' || g,
                   'ready', 'live', 'ajob_held_' || g || '_1'
            FROM generate_series(1, $1) g
            """,
            count,
        )
        for table in (
            "agent_threads",
            "agent_jobs",
            "agent_sandboxes",
            "agent_thread_sandbox_memberships",
        ):
            await conn.execute(f"ANALYZE {table}")


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def test_a_claim_reads_no_sandbox_of_the_turns_it_passes(job_store, job_pool):
    """Turns held for another host leave this host's claim without reading their groups."""
    await _queue_follow_ups_elsewhere(job_pool, _HELD)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    claim_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    try:
        claimed = await _claim(Storage(claim_pool), worker_id="w1", lease_ttl_seconds=60)
    finally:
        await claim_pool.close()
    # Every queued turn is a follow-up of a group another host holds.
    assert claimed is None

    (statement,) = [item for item in captured if "FOR UPDATE OF j SKIP LOCKED" in item.query]
    async with job_pool.acquire() as conn:
        # Run again exactly as sent; it locks nothing it would keep.
        transaction = conn.transaction()
        await transaction.start()
        try:
            plan = await conn.fetchval(
                f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
            )
        finally:
            await transaction.rollback()
    reads = [
        node["Actual Loops"]
        for node in _plan_nodes(json.loads(plan)[0]["Plan"])
        if node.get("Relation Name") == "agent_thread_pull_requests"
    ]
    assert reads, "the claim no longer reads any conversation's pull request"
    assert max(reads) <= 1, f"the claim read the pull requests of {max(reads)} conversations"


@pytest.mark.parametrize(("release", "read"), [("this", 0), ("earlier", 1)])
async def test_a_claim_does_not_read_the_events_of_a_long_turn(job_store, job_pool, release, read):
    """It counts the turn's returns on its attempts, and looks up only a reason missing there."""
    turn = await create_job(job_store)
    long = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert long is not None
    await job_pool.execute(
        "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload) "
        "SELECT $1, $2, g, 'raw', '{}' FROM generate_series(1, 2000) g",
        turn["id"],
        long["attempt_id"],
    )
    await expire_attempt(job_pool, job_store, long["attempt_id"])
    assert await job_store.attempt_commands.reap_expired()
    returned = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert returned is not None
    assert await job_store.attempt_commands.release_claim(
        job_id=turn["id"],
        attempt_id=returned["attempt_id"],
        reason="sandbox_manager_unavailable",
        retry_after_seconds=0,
    )
    await as_released_by(job_pool, returned["attempt_id"], release)
    await job_pool.execute("ANALYZE agent_attempts, agent_job_events")

    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    claim_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    try:
        claimed = await _claim(Storage(claim_pool), worker_id="w1", lease_ttl_seconds=60)
    finally:
        await claim_pool.close()
    assert claimed is not None and claimed["unserved_attempts"] == 1

    (statement,) = [item for item in captured if "INSERT INTO agent_attempts" in item.query]
    async with job_pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            # Run again as sent, once the attempt it made has given up its number.
            await conn.execute(
                "UPDATE agent_attempts SET attempt_no = 100 WHERE id = $1", claimed["attempt_id"]
            )
            # The table holds little but this turn, so its size would decide the plan.
            await conn.execute("SET LOCAL enable_seqscan = off")
            plan = await conn.fetchval(
                f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
            )
        finally:
            await transaction.rollback()
    events = [
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"]
        for node in _plan_nodes(json.loads(plan)[0]["Plan"])
        if node.get("Relation Name") == "agent_job_events"
    ]
    # Once for the count and once for the time.
    assert events == [read, read]

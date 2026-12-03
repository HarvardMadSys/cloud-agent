"""Recent insights stay eligible while the indexed read avoids old history."""

import json

import pytest
from tests.integration.storage.test_agent_job_store import _create_job
from tests.integration.storage.test_conversation_queries_store import (
    _OWNER as _HEAVY_OWNER,
    _seed_one_heavy_owner,
)
from tests.support.plans import PLANNED_EVERY_RUN, read_on_one_connection

from cloud_agent.storage.repositories.work_insights import (
    RECENT_REQUESTS_SQL,
    PostgresWorkInsightsRepository,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_projection_tracks_deleted_threads_and_mid_turn_goal_requests(job_store, job_pool):
    job = await _create_job(job_store, user_id="alice", task_prompt="First")
    async with job_pool.acquire() as conn:
        thread = await conn.fetchval("SELECT thread_id FROM agent_jobs WHERE id=$1", job["id"])
        await conn.execute("UPDATE agent_threads SET deleted_at=NOW() WHERE id=$1", thread)
        assert await conn.fetchval("SELECT count(*) FROM agent_recent_requests") == 0
        assert await job_store.work_insights.recent_requests("alice") == []
        await conn.execute("UPDATE agent_threads SET deleted_at=NULL WHERE id=$1", thread)
        assert await job_store.work_insights.recent_requests("alice") == ["First"]
        await conn.execute("UPDATE agent_jobs SET turn_source='goal' WHERE id=$1", job["id"])
        await conn.execute(
            "INSERT INTO agent_thread_messages(thread_id,job_id,role,content,mid_turn) "
            "VALUES ($1,$2,'user','During goal',TRUE)",
            thread,
            job["id"],
        )
        assert await job_store.work_insights.recent_requests("alice") == ["During goal"]


async def test_recent_request_plan_visits_a_page_from_large_history(job_store, job_pool):
    job = await _create_job(job_store, user_id="alice", task_prompt="Newest")
    async with job_pool.acquire() as conn:
        thread = await conn.fetchval("SELECT thread_id FROM agent_jobs WHERE id=$1", job["id"])
        await conn.execute(
            "INSERT INTO agent_thread_messages(thread_id,job_id,role,content,mid_turn,created_at) "
            "SELECT $1,$2,'user','Historic request ' || n,TRUE,NOW()-make_interval(secs=>n) "
            "FROM generate_series(1,100000) n",
            thread,
            job["id"],
        )
        await conn.execute(
            "ANALYZE agent_recent_requests; ANALYZE agent_thread_messages; "
            "ANALYZE agent_jobs; ANALYZE agent_threads"
        )
        plan = json.loads(
            await conn.fetchval(
                "EXPLAIN (ANALYZE, FORMAT JSON) " + RECENT_REQUESTS_SQL, "alice", 50
            )
        )[0]["Plan"]
    nodes = []

    def visit(node):
        nodes.append(node)
        for child in node.get("Plans", []):
            visit(child)

    visit(plan)
    projected = [node for node in nodes if node.get("Relation Name") == "agent_recent_requests"]
    assert len(projected) == 1
    assert projected[0]["Index Name"] == "idx_agent_recent_requests_owner"
    assert projected[0]["Actual Rows"] <= 50
    assert len(await job_store.work_insights.recent_requests("alice")) == 50


async def test_recent_requests_are_planned_for_their_owner_on_every_read(job_pool):
    """A connection that has served the read five times still plans it for its owner.

    The generic plan walked the owner's conversations to find their newest
    requests: with 10,000 of them, 170 ms instead of 1.4 ms. Seven reads on
    one connection: planned for the owner every time, and nothing the read
    sets stays on the connection.
    """
    async with job_pool.acquire() as conn:
        await _seed_one_heavy_owner(conn)
        await conn.execute(
            "INSERT INTO agent_thread_messages (thread_id, job_id, role, content) "
            "SELECT thread_id, id, 'user', 'Request ' || id FROM agent_jobs"
        )
        await conn.execute("ANALYZE agent_recent_requests, agent_thread_messages")

    answers, plans, setting = await read_on_one_connection(
        lambda reading: PostgresWorkInsightsRepository(reading).recent_requests(_HEAVY_OWNER),
        "agent_recent_requests",
    )

    assert plans == [PLANNED_EVERY_RUN]
    assert setting == "auto"
    assert all(answer == answers[0] for answer in answers)
    assert len(answers[0]) == 50

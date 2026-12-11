"""A conversation's goal against Postgres: the shape its columns hold.

The wakeup queue and its partial indexes, the columns a goal no longer has,
and a round bound that is optional, positive and never outlives its objective.
"""

from __future__ import annotations

import asyncpg
import pytest
from tests.support.agent_jobs import create_job as _create_job
from tests.support.db import db_config

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_the_upgraded_schema_has_the_wakeup_queue_and_its_partial_indexes(upgrade_store):
    """The scheduling obligation is a row, and the two hot lookups are partial."""
    await _create_job(upgrade_store)
    config = db_config()

    conn = await asyncpg.connect(**config)
    try:
        indexes = {
            row["indexname"]: row["indexdef"]
            for row in await conn.fetch(
                "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'agent_goal_wakeups'"
            )
        }
        trigger_check = await conn.fetchval(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'agent_goal_wakeups'::regclass AND conname = "
            "'agent_goal_wakeups_trigger_check'"
        )
    finally:
        await conn.close()

    # One live wakeup per event, and the consumer's "what is due" query.
    assert "WHERE (state = 'pending'::text)" in indexes["uq_agent_goal_wakeups_event"]
    assert "(thread_id, trigger, trigger_ref)" in indexes["uq_agent_goal_wakeups_event"]
    assert "WHERE (state = 'pending'::text)" in indexes["idx_agent_goal_wakeups_due"]
    assert "(not_before)" in indexes["idx_agent_goal_wakeups_due"]
    # A wakeup is an obligation, never an authorization: only the two events
    # that can owe one may name a trigger.
    assert "'owner'::text" in trigger_check and "'finish'::text" in trigger_check


async def test_the_old_blocked_columns_are_gone(upgrade_store):
    """``blocked`` is a pause reason now; nothing writes a streak any more."""
    await _create_job(upgrade_store)

    conn = await asyncpg.connect(**db_config())
    try:
        columns = {
            row["column_name"]
            for row in await conn.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'agent_threads'"
            )
        }
    finally:
        await conn.close()

    assert columns & {"goal_blocked_code", "goal_blocked_message", "goal_blocked_streak"} == set()
    assert {"goal_id", "goal_pause_detail", "goal_completion_basis"} <= columns
    assert "goal_repairs_used" in columns


async def test_a_round_bound_is_optional_positive_and_never_outlives_its_objective(
    job_store, job_pool
):
    """An objective on its own is a goal; a bound is an optional extra.

    No value is how "no limit" is spelled: there is no ceiling and no default.
    A bound that is present is bounded below, so ``0`` is not a way to spell
    "unlimited", and a bound with no objective would be a bound on nothing.
    """
    from cloud_agent.schemas.goals import GoalInput

    job = await _create_job(job_store, goal=GoalInput(objective="ship it", max_rounds=5))

    async def write(sql: str) -> None:
        async with job_pool.acquire() as conn:
            await conn.execute(sql, job["thread_id"])

    for refused_sql in (
        "UPDATE agent_threads SET goal_max_rounds = 0 WHERE id = $1",
        "UPDATE agent_threads SET goal_objective = NULL, goal_id = NULL, "
        "goal_state = NULL WHERE id = $1",
    ):
        with pytest.raises(asyncpg.CheckViolationError) as refused:
            await write(refused_sql)
        assert refused.value.constraint_name == "ck_agent_threads_goal_shape"
    # No ceiling: an owner who states a number is not second-guessed about its size.
    await write("UPDATE agent_threads SET goal_max_rounds = 5000 WHERE id = $1")
    await write("UPDATE agent_threads SET goal_max_rounds = NULL WHERE id = $1")

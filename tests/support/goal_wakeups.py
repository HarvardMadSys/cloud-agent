"""Goal wakeups written and read directly, for the goal store's tests.

A case about the wakeup queue arranges an obligation, or reads back the one a
round left, without the controller in the way: :func:`arm_test_wakeup` inserts
one by hand, :func:`arm_finish` arms what a finished round owes with the
function its terminal commit runs, and :func:`pending_wakeup` reads a
conversation's newest pending one.
"""

from __future__ import annotations

import uuid
from typing import Any

from cloud_agent.storage._sql.goals import arm_finish_wakeup
from cloud_agent.storage.repositories.goal_wakeups import _WAKEUP_COLUMNS


async def arm_test_wakeup(pool, *, job: dict, trigger_ref: str = "test:1") -> str:
    """One obligation of a conversation, inserted by hand for the queue's own cases."""
    async with pool.acquire() as conn:
        wakeup_id = await conn.fetchval(
            "INSERT INTO agent_goal_wakeups (id, thread_id, goal_id, revision, trigger, trigger_ref) "
            "VALUES ($1, $2, 'goal-x', 1, 'owner', $3) RETURNING id",
            uuid.uuid4().hex,
            job["thread_id"],
            trigger_ref,
        )
    assert wakeup_id is not None
    return wakeup_id


async def arm_finish(pool, job_id: str) -> str:
    """Arm what a finished round owes, with the function its terminal commit runs.

    The goal store tests' ``_finish`` makes a turn terminal by hand, so it arms
    nothing itself.
    """
    async with pool.acquire() as conn, conn.transaction():
        turn = await conn.fetchrow(
            "SELECT thread_id, turn_source, goal_id, goal_revision FROM agent_jobs WHERE id = $1",
            job_id,
        )
        await arm_finish_wakeup(conn, turn, job_id=job_id)
        wakeup_id = await conn.fetchval(
            "SELECT id FROM agent_goal_wakeups "
            "WHERE trigger = 'finish' AND trigger_ref = $1 AND state = 'pending'",
            f"job:{job_id}",
        )
    assert wakeup_id is not None
    return wakeup_id


async def pending_wakeup(pool, thread_id: str) -> dict[str, Any] | None:
    """The newest unprocessed wakeup of a conversation, if any.

    In the columns a claim returns, so that a case can compare the two rows.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT {_WAKEUP_COLUMNS} FROM agent_goal_wakeups "
            "WHERE thread_id = $1 AND state = 'pending' ORDER BY created_at DESC LIMIT 1",
            thread_id,
        )
    return None if row is None else dict(row)

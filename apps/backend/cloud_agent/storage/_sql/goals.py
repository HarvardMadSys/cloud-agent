"""Goal SQL shared by the repositories and the paths that run inside another writer's transaction.

A turn that ends outside the ordinary finish handler (cancelled in the queue,
reaped, or its context lost) only ever *pauses* its goal, with a reason and a
detail: it then waits for its owner, spending nothing.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from cloud_agent.domain.goals import WAITS_FOR_MESSAGE, WAITS_FOR_TURN

if TYPE_CHECKING:
    from typing import Any

#: How many automatic rounds the goal of thread ``t`` has spent, ``work`` and
#: ``repair`` alike: once each, however many attempts one took. An ``aborted``
#: attempt is free, since its claim was handed back before the turn began.
#:
#: Counted, not stored: a claim incrementing a counter would write the
#: conversation while holding its job, the reverse of the lock order.
SPENT_ROUNDS_SQL = """(
        SELECT count(*) FROM agent_jobs work
        WHERE work.thread_id = t.id
          AND work.turn_source = 'goal'
          AND work.goal_id = t.goal_id
          AND work.goal_id IS NOT NULL
          AND EXISTS (
                SELECT 1 FROM agent_attempts a
                WHERE a.job_id = work.id AND a.status <> 'aborted'
          )
    )"""

ROUNDS_USED_SQL = f"{SPENT_ROUNDS_SQL} AS goal_rounds_used"

#: Create, replace or edit a goal, in one statement: PostgreSQL validates a CHECK
#: per statement, and no order of separate writes satisfies them all.
#:
#: ``$2`` objective, ``$3`` max_rounds or ``NULL``, ``$4`` the identity to
#: mint, ``$5`` the state to leave the goal in, ``$6`` force a fresh identity (a
#: goal that had already completed, set again), ``$7`` the sentence a paused
#: edit leaves behind, ``$8`` whether the request said anything about the bound.
#:
#: ``$8`` false leaves the bound alone, so an edit of the objective does not
#: delete it; true with ``$3`` ``NULL`` lifts it.
#:
#: A new objective mints a new ``goal_id``, so rounds spent on the old one do not
#: count. The revision moves on every accepted write, so a queued round carrying
#: an older one is discarded.
SET_GOAL_SQL = """
UPDATE agent_threads
SET goal_objective = $2,
    goal_max_rounds = CASE WHEN $8 THEN $3 ELSE goal_max_rounds END,
    goal_id = CASE WHEN $6 OR goal_id IS NULL OR goal_objective IS DISTINCT FROM $2
                        OR goal_state = 'complete'
                   THEN $4 ELSE goal_id END,
    goal_state = $5,
    goal_pause_reason = CASE WHEN $5 = 'active' THEN NULL ELSE COALESCE(goal_pause_reason, 'user') END,
    goal_pause_detail = CASE WHEN $5 = 'active' THEN NULL
                             ELSE COALESCE(goal_pause_detail, $7) END,
    goal_completion_basis = NULL,
    goal_completed_by_job_id = NULL,
    goal_created_at = COALESCE(goal_created_at, NOW()),
    goal_revision = goal_revision + 1,
    goal_updated_at = NOW(),
    updated_at = NOW()
WHERE id = $1
RETURNING id
"""

#: What a goal says when it is paused by an edit that did not resume it.
EDITED_WHILE_PAUSED_DETAIL = "the goal was edited while paused; resume it to continue working"

#: Whether thread ``$1`` is active on objective ``$2`` and bound ``$3``, unless ``$4`` says that
#: the request left the bound out, and the round this goal asked for is still queued.
ROUND_AS_WRITTEN_SQL = """
SELECT EXISTS (
    SELECT 1 FROM agent_threads t
    JOIN agent_jobs j ON j.thread_id = t.id AND j.goal_id = t.goal_id
                     AND j.goal_revision = t.goal_revision
    WHERE t.id = $1 AND t.goal_state = 'active' AND t.goal_objective = $2
      AND (NOT $4 OR t.goal_max_rounds IS NOT DISTINCT FROM $3)
      AND j.state = 'queued' AND j.turn_source = 'goal'
)
"""

#: Pause the active goals behind several threads, in the caller's transaction.
#: ``$2`` reason, ``$3`` detail.
PAUSE_GOALS_SQL = """
UPDATE agent_threads t
SET goal_state = 'paused', goal_pause_reason = $2,
    goal_pause_detail = COALESCE($3, goal_pause_detail),
    goal_completion_basis = NULL, goal_completed_by_job_id = NULL,
    goal_revision = t.goal_revision + 1,
    goal_updated_at = NOW(), updated_at = NOW()
WHERE t.id = ANY($1::text[]) AND t.goal_state = 'active'
RETURNING t.id
"""


#: One obligation for a conversation's active goal, unless it already has one
#: pending. The CTE re-reads the thread row under its lock.
_ARM_GOAL_WAKEUP_SQL = """
WITH locked AS (
    SELECT id, goal_id, goal_revision
    FROM agent_threads
    WHERE id = $2 AND goal_state = 'active' AND goal_id IS NOT NULL
    FOR NO KEY UPDATE
)
INSERT INTO agent_goal_wakeups
    (id, thread_id, goal_id, revision, trigger, trigger_ref)
SELECT $1, locked.id, locked.goal_id, locked.goal_revision, $3, $4
FROM locked
WHERE NOT EXISTS (
    SELECT 1 FROM agent_goal_wakeups pending
    WHERE pending.thread_id = locked.id AND pending.state = 'pending'
)
ON CONFLICT (thread_id, trigger, trigger_ref) WHERE state = 'pending'
DO NOTHING
RETURNING id
"""


async def arm_goal_wakeup(
    conn: Any,
    *,
    thread_id: str,
    trigger: str,
    trigger_ref: str,
) -> str | None:
    """Record that this conversation's active goal has to be looked at.

    Returns the wakeup id, or ``None`` when there is no active goal or it
    already has an obligation pending.
    """
    return await conn.fetchval(
        _ARM_GOAL_WAKEUP_SQL,
        uuid.uuid4().hex,
        thread_id,
        trigger,
        trigger_ref,
    )


async def insert_goal_wakeup(
    conn: Any,
    *,
    thread_id: str,
    goal_id: str | None,
    revision: int,
    trigger: str,
    trigger_ref: str,
) -> str | None:
    """Insert one scheduling obligation, or nothing when it is already pending.

    The unique index covers ``pending`` rows only, so a processed one does not
    block a new event of the same name.
    """
    return await conn.fetchval(
        """
        INSERT INTO agent_goal_wakeups
            (id, thread_id, goal_id, revision, trigger, trigger_ref)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (thread_id, trigger, trigger_ref) WHERE state = 'pending'
        DO NOTHING
        RETURNING id
        """,
        uuid.uuid4().hex,
        thread_id,
        goal_id,
        revision,
        trigger,
        trigger_ref,
    )


async def void_goal_wakeups(conn: Any, thread_id: str, detail: str) -> None:
    """Close the pending wakeups, so none can resurrect a goal that moved on."""
    await conn.execute(
        "UPDATE agent_goal_wakeups SET state = 'processed', detail = $2, "
        "lease_owner = NULL, lease_expires_at = NULL, updated_at = NOW() "
        "WHERE thread_id = $1 AND state = 'pending'",
        thread_id,
        detail,
    )


async def arm_stopped_turn_wakeup(conn: Any, *, thread_id: str, job_id: str) -> None:
    """Have the active goal judged by the turn its owner is stopping, in the Stop's transaction.

    A goal write arms an ``owner`` wakeup, which asks for the next round whatever the last turn
    came to. One given before the Stop would undo it, so the turn's own ``finish`` wakeup takes
    the place of all that are pending. A goal write given after the Stop moves the revision and
    arms a wakeup of its own, so that one counts. The caller holds the conversation's lock.
    """
    await void_goal_wakeups(conn, thread_id, "the owner stopped the turn")
    await arm_goal_wakeup(conn, thread_id=thread_id, trigger="finish", trigger_ref=f"job:{job_id}")


#: Of a wakeup: nobody is judging it. Whoever does looks at the chat again before it is put back.
_NOT_TAKEN_SQL = """state = 'pending' AND waiting_job_id IS NULL
          AND (lease_expires_at IS NULL OR lease_expires_at < clock_timestamp())"""


async def park_wakeups(conn: Any, *, thread_id: str, job_id: str) -> None:
    """Have the goal wait for a person's new turn, in the transaction that makes it.

    A wakeup that was put back for a while would otherwise miss the end of a shorter turn. The goal
    is judged at that end, whatever it was put back for. The caller holds the conversation's lock.
    """
    await conn.execute(
        f"""
        UPDATE agent_goal_wakeups
        SET waiting_job_id = $2, detail = $3, not_before = LEAST(not_before, NOW()),
            lease_owner = NULL, lease_expires_at = NULL, updated_at = NOW()
        WHERE thread_id = $1 AND {_NOT_TAKEN_SQL}
        """,
        thread_id,
        job_id,
        WAITS_FOR_TURN,
    )


async def end_wait_for_message(conn: Any, *, thread_id: str) -> None:
    """Make a goal due that waits for a message, now that the message is deleted or held.

    Another message may wait behind it. The look at the chat that follows sends that one first.
    The caller holds the conversation's lock.
    """
    await conn.execute(
        f"""
        UPDATE agent_goal_wakeups SET not_before = NOW(), updated_at = NOW()
        WHERE thread_id = $1 AND {_NOT_TAKEN_SQL} AND not_before > NOW() AND detail = $2
        """,
        thread_id,
        WAITS_FOR_MESSAGE,
    )


async def free_parked_wakeups(conn: Any, *, job_id: str) -> None:
    """Free every wakeup that waits for this turn, in the transaction that ends it."""
    await conn.execute(
        """
        UPDATE agent_goal_wakeups
        SET waiting_job_id = NULL, lease_owner = NULL, lease_expires_at = NULL,
            updated_at = NOW()
        WHERE waiting_job_id = $1 AND state = 'pending'
        """,
        job_id,
    )


async def arm_finish_wakeup(conn: Any, turn: Any, *, job_id: str) -> None:
    """Record the scheduling obligation a finished turn implies, in its transaction.

    Every wakeup parked behind this turn is released, and an automatic round
    arms a ``finish`` wakeup of its own, identified by the turn, so that a
    replayed finish finds the one it already made. A report counts for the goal as
    the owner has written it since, in place of the round that the write asked for.
    """
    thread_id = turn["thread_id"]
    if thread_id is None:
        return
    await free_parked_wakeups(conn, job_id=job_id)
    if turn["turn_source"] != "goal" or turn["goal_id"] is None:
        return
    if await _reported_to_a_newer_revision(conn, thread_id=thread_id, job_id=job_id):
        await void_goal_wakeups(conn, thread_id, "the round reported on the goal")
        await arm_goal_wakeup(
            conn, thread_id=thread_id, trigger="finish", trigger_ref=f"job:{job_id}"
        )
        return
    await insert_goal_wakeup(
        conn,
        thread_id=thread_id,
        goal_id=turn["goal_id"],
        revision=int(turn["goal_revision"] or 0),
        trigger="finish",
        trigger_ref=f"job:{job_id}",
    )


async def _reported_to_a_newer_revision(conn: Any, *, thread_id: str, job_id: str) -> bool:
    """Whether a round reported on the active goal, which its owner wrote during the round.

    A resume or a new round limit asks for the next round without looking at the last one, but
    this one has said that the goal is complete, or needs an answer. A new objective is another
    goal, about which the report says nothing, and a person's message comes before either.
    """
    return bool(
        await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id
                WHERE j.id = $2 AND t.id = $1
                  AND t.goal_state = 'active' AND t.goal_id = j.goal_id
                  AND t.goal_revision <> j.goal_revision
                  AND j.state = 'succeeded' AND NOT j.cancel_requested
                  AND j.goal_report_parse = 'valid'
                  AND t.user_input_seq = j.input_seq_at_create
            )
            """,
            thread_id,
            job_id,
        )
    )


async def goal_after_terminal(
    conn: Any,
    *,
    job_id: str,
    thread_id: str,
    state: str,
    detail: str | None = None,
) -> bool:
    """Pause the goal behind a job this caller has just made terminal.

    The caller holds the conversation's lock and then the job's. Only an
    automatic round pauses a goal this way, and only the goal it was created
    for: one still running when the objective is replaced is no verdict on the
    new goal. Not revision-fenced, unlike ``pause_goal``: a reaper has no
    revision to offer. A stopped round leaves the goal to an ``owner`` wakeup
    that is pending: the Stop closed the earlier ones, so its goal write is newer.
    """
    reason = "cancelled" if state == "cancelled" else "execution_failed"
    return bool(
        await conn.fetchval(
            """
            UPDATE agent_threads t
            SET goal_state = 'paused', goal_pause_reason = $3,
                goal_pause_detail = COALESCE($4, 'the automatic round that was '
                                               'running did not finish'),
                goal_completion_basis = NULL, goal_completed_by_job_id = NULL,
                goal_revision = t.goal_revision + 1,
                goal_updated_at = NOW(), updated_at = NOW()
            FROM agent_jobs j
            WHERE t.id = $1 AND j.id = $2 AND j.thread_id = t.id
              AND t.goal_state = 'active'
              AND j.turn_source = 'goal'
              AND j.goal_id = t.goal_id
              AND NOT ($3 = 'cancelled' AND EXISTS (
                    SELECT 1 FROM agent_goal_wakeups w
                    WHERE w.thread_id = t.id AND w.state = 'pending' AND w.trigger = 'owner'
              ))
            RETURNING t.id
            """,
            thread_id,
            job_id,
            reason,
            detail,
        )
    )

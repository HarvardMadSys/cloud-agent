"""Postgres implementation of the conversation-goal port.

Every write is fenced by the goal's ``revision``: an owner editing and the platform applying a
finished turn's decision may not silently overwrite each other. A write that leaves an active
goal with something to do records a wakeup in the same transaction.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, override

from cloud_agent.goals.models import (
    MAX_REASON_CHARS,
    GoalConflict,
)
from cloud_agent.ports.goals import GoalRepository
from cloud_agent.storage._sql.goals import (
    CANCEL_QUEUED_GOAL_ROUNDS_SQL,
    EDITED_WHILE_PAUSED_DETAIL,
    PAUSE_GOALS_SQL,
    ROUNDS_USED_SQL,
    SET_GOAL_SQL,
    SPENT_ROUNDS_SQL,
)
from cloud_agent.storage._sql.rows import thread_goal
from cloud_agent.storage.repositories.goal_wakeups import caller_transaction

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.domain.goals import GoalAction, GoalPauseReason
    from cloud_agent.schemas.goals import GoalInput

_GOAL_COLUMN_NAMES = (
    "goal_id",
    "goal_objective",
    "goal_state",
    "goal_pause_reason",
    "goal_pause_detail",
    "goal_revision",
    "goal_max_rounds",
    "goal_completion_basis",
    "goal_completed_by_job_id",
    "goal_created_at",
    "goal_updated_at",
)

_GOAL_COLUMNS = ", ".join(_GOAL_COLUMN_NAMES)

#: With the two derived counters, for a read that has ``agent_threads t`` in scope.
_GOAL_READ_COLUMNS = f"{_GOAL_COLUMNS}, {ROUNDS_USED_SQL}"

GOAL_STATE_COLUMNS = (
    "goal_id, goal_objective, goal_state, goal_revision, goal_max_rounds, "
    "goal_pause_reason, goal_pause_detail"
)

#: A queued automatic round ``j`` that no longer matches the goal of its
#: conversation ``t``, which the claim statement would never hand out.
_STALE_ROUND_SQL = """
    j.thread_id = t.id AND j.state = 'queued' AND j.turn_source = 'goal'
    AND (
          t.goal_state IS DISTINCT FROM 'active'
          OR t.goal_id IS DISTINCT FROM j.goal_id
          OR t.goal_revision IS DISTINCT FROM j.goal_revision
    )
"""


def new_goal_id() -> str:
    """A fresh goal identity. Opaque and never reused."""
    return uuid.uuid4().hex


async def _read_goal(conn: Any, thread_id: str) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        f"SELECT {_GOAL_READ_COLUMNS} FROM agent_threads t WHERE t.id = $1", thread_id
    )
    return None if row is None else thread_goal(row)


async def _void_wakeups(conn: Any, thread_id: str, detail: str) -> None:
    """Close the pending wakeups, so none can resurrect a goal that moved on."""
    await conn.execute(
        "UPDATE agent_goal_wakeups SET state = 'processed', detail = $2, "
        "lease_owner = NULL, lease_expires_at = NULL, updated_at = NOW() "
        "WHERE thread_id = $1 AND state = 'pending'",
        thread_id,
        detail,
    )


class PostgresGoalRepository(GoalRepository):
    """Conversation goals: identities, revisions, and the rounds they own."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def get_goal(self, *, thread_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            return await _read_goal(conn, thread_id)

    @override
    async def lock_goal_state(self, *, thread_id: str, conn: Any) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            f"SELECT {_GOAL_READ_COLUMNS} FROM agent_threads t WHERE t.id = $1 FOR UPDATE OF t",
            thread_id,
        )
        return None if row is None else thread_goal(row)

    @override
    async def live_turn_id(self, *, thread_id: str, conn: Any | None = None) -> str | None:
        sql = (
            "SELECT id FROM agent_jobs WHERE thread_id = $1 "
            "AND state IN ('queued', 'running') "
            "ORDER BY CASE WHEN state = 'running' THEN 0 ELSE 1 END, turn_no DESC LIMIT 1"
        )
        async with caller_transaction(self._pool, conn) as own:
            return await own.fetchval(sql, thread_id)

    @override
    async def get_thread_goal_state(self, *, user_id: str, thread_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT {_GOAL_READ_COLUMNS}
                FROM agent_threads t
                WHERE t.id = $1 AND t.user_id = $2 AND t.deleted_at IS NULL
                """,
                thread_id,
                user_id,
            )
        if row is None:
            return None
        return {"goal": thread_goal(row), "revision": int(row["goal_revision"] or 0)}

    @override
    async def has_pending_turn(self, *, thread_id: str, conn: Any | None = None) -> bool:
        sql = (
            "SELECT EXISTS (SELECT 1 FROM agent_jobs "
            "WHERE thread_id = $1 AND state IN ('queued', 'running'))"
        )
        async with caller_transaction(self._pool, conn) as own:
            return bool(await own.fetchval(sql, thread_id))

    @override
    async def set_goal(
        self,
        *,
        thread_id: str,
        user_id: str,
        goal: GoalInput,
        expected_revision: int | None = None,
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            current = await conn.fetchrow(
                f"""
                SELECT {GOAL_STATE_COLUMNS}
                FROM agent_threads
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                FOR UPDATE
                """,
                thread_id,
                user_id,
            )
            if current is None:
                return None
            revision = int(current["goal_revision"] or 0)
            if expected_revision is not None and expected_revision != revision:
                raise GoalConflict("This goal changed since you read it. Reload and try again.")
            # A finished goal is authorized again under a new identity, or an old report would
            # look current.
            reauthorized = current["goal_state"] == "complete"
            # Only the owner starts a paused goal again.
            state = "paused" if current["goal_state"] == "paused" else "active"
            await conn.execute(
                SET_GOAL_SQL,
                thread_id,
                goal.objective,
                goal.max_rounds,
                new_goal_id(),
                state,
                reauthorized,
                EDITED_WHILE_PAUSED_DETAIL,
                # Only an explicit ``null`` lifts the owner's bound.
                goal.states_max_rounds,
            )
            # A queued round belongs to the objective it was written for.
            await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, [thread_id])
            written = await conn.fetchrow(
                f"SELECT {_GOAL_READ_COLUMNS} FROM agent_threads t WHERE t.id = $1",
                thread_id,
            )
            if state == "active" and written is not None:
                await _arm(
                    conn,
                    thread_id=thread_id,
                    goal_id=str(written["goal_id"]),
                    revision=int(written["goal_revision"]),
                    trigger="owner",
                    trigger_ref=f"set:{written['goal_revision']}",
                )
        return thread_goal(written)

    @override
    async def pause_goal(
        self,
        *,
        thread_id: str,
        revision: int,
        reason: GoalPauseReason,
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            written = await conn.fetchrow(
                """
                UPDATE agent_threads
                SET goal_state = 'paused', goal_pause_reason = $3,
                    goal_pause_detail = $4,
                    goal_completion_basis = NULL, goal_completed_by_job_id = NULL,
                    goal_revision = goal_revision + 1,
                    goal_updated_at = NOW(), updated_at = NOW()
                WHERE id = $1 AND goal_revision = $2 AND goal_state = 'active'
                RETURNING id
                """,
                thread_id,
                revision,
                reason,
                _pause_detail(reason),
            )
            if written is None:
                return None
            await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, [thread_id])
            await _void_wakeups(conn, thread_id, "goal paused")
            return await _read_goal(conn, thread_id)

    @override
    async def resume_goal(
        self, *, thread_id: str, user_id: str, revision: int
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            # Checked in the write: a delete that commits after the caller's read keeps the
            # revision of a paused goal, and its rounds would run where nobody can see them.
            written = await conn.fetchrow(
                """
                UPDATE agent_threads t
                SET goal_state = 'active', goal_pause_reason = NULL,
                    goal_pause_detail = NULL,
                    goal_max_rounds = CASE
                        WHEN t.goal_max_rounds IS NOT NULL
                             AND t.goal_max_rounds <= """
                + SPENT_ROUNDS_SQL
                + """
                        THEN NULL
                        ELSE t.goal_max_rounds
                    END,
                    goal_completion_basis = NULL, goal_completed_by_job_id = NULL,
                    goal_revision = goal_revision + 1,
                    goal_updated_at = NOW(), updated_at = NOW()
                WHERE t.id = $1 AND t.user_id = $2 AND t.goal_revision = $3
                  AND t.goal_state = 'paused' AND t.deleted_at IS NULL
                RETURNING t.id, t.goal_id, t.goal_revision
                """,
                thread_id,
                user_id,
                revision,
            )
            if written is None:
                return None
            await _void_wakeups(conn, thread_id, "superseded by resume")
            await _arm(
                conn,
                thread_id=thread_id,
                goal_id=str(written["goal_id"]),
                revision=int(written["goal_revision"]),
                trigger="owner",
                trigger_ref=f"resume:{written['goal_revision']}",
            )
            return await _read_goal(conn, thread_id)

    @override
    async def clear_goal(
        self, *, thread_id: str, user_id: str, expected_revision: int | None = None
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if expected_revision is not None:
                current = await conn.fetchrow(
                    """
                    SELECT goal_revision
                    FROM agent_threads
                    WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                    FOR UPDATE
                    """,
                    thread_id,
                    user_id,
                )
                if current is not None and expected_revision != int(current["goal_revision"] or 0):
                    raise GoalConflict("This goal changed since you read it. Reload and try again.")
            cleared = await conn.fetchval(
                """
                UPDATE agent_threads
                SET goal_objective = NULL, goal_id = NULL, goal_state = NULL,
                    goal_pause_reason = NULL, goal_pause_detail = NULL,
                    goal_max_rounds = NULL,
                    goal_completion_basis = NULL, goal_completed_by_job_id = NULL,
                    goal_revision = goal_revision + 1,
                    goal_updated_at = NOW(), updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                  AND goal_objective IS NOT NULL
                RETURNING id
                """,
                thread_id,
                user_id,
            )
            if cleared is None:
                return False
            await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, [thread_id])
            await _void_wakeups(conn, thread_id, "goal cleared")
        return True

    @override
    async def apply_action(
        self,
        *,
        thread_id: str,
        revision: int,
        action: GoalAction,
        pause_reason: GoalPauseReason | None = None,
        pause_detail: str | None = None,
        completed_by_job_id: str | None = None,
        conn: Any | None = None,
    ) -> dict[str, Any] | None:
        state, reason, detail, basis, completed_by = _action_columns(
            action, pause_reason, pause_detail, completed_by_job_id
        )
        async with caller_transaction(self._pool, conn) as own:
            row = await own.fetchrow(
                f"""
            UPDATE agent_threads
            SET goal_state = COALESCE($3, goal_state),
                -- A ``none`` decision keeps why the goal stopped.
                goal_pause_reason = CASE WHEN $3::text IS NULL
                                         THEN goal_pause_reason ELSE $4 END,
                goal_pause_detail = CASE WHEN $3::text IS NULL
                                         THEN goal_pause_detail ELSE $5 END,
                goal_completion_basis = CASE WHEN $3::text IS NULL
                                             THEN goal_completion_basis ELSE $6 END,
                goal_completed_by_job_id = CASE WHEN $3::text IS NULL
                                                THEN goal_completed_by_job_id ELSE $7 END,
                goal_revision = CASE WHEN $3::text IS NULL THEN goal_revision
                                     ELSE goal_revision + 1 END,
                goal_updated_at = NOW(), updated_at = NOW()
            WHERE id = $1 AND goal_revision = $2 AND goal_state IS NOT NULL
            RETURNING {_GOAL_COLUMNS}
            """,
                thread_id,
                revision,
                state,
                reason,
                detail,
                basis,
                completed_by,
            )
            if row is None:
                return None
            if action.kind in ("pause", "complete"):
                await own.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, [thread_id])
                await _void_wakeups(own, thread_id, f"goal {state}")
        return thread_goal(row)

    @override
    async def sweep_goal_scheduling(
        self, *, arm_after_seconds: float, stalled_after_seconds: float
    ) -> dict[str, list[str]]:
        async with self._pool.acquire() as conn, conn.transaction():
            # Registering a wait is a second write, so the turn can settle before it is named.
            unparked = await conn.fetch(
                """
                UPDATE agent_goal_wakeups w
                SET waiting_job_id = NULL, updated_at = NOW()
                FROM agent_jobs blocker
                WHERE blocker.id = w.waiting_job_id
                  AND blocker.state IN ('succeeded', 'failed', 'cancelled')
                  AND w.state = 'pending'
                RETURNING w.id
                """
            )
            rearm = await conn.fetch(
                """
                SELECT t.id AS thread_id, t.goal_id, t.goal_revision
                FROM agent_threads t
                WHERE t.goal_state = 'active' AND t.goal_objective IS NOT NULL
                  AND NOT EXISTS (
                        SELECT 1 FROM agent_jobs pending
                        WHERE pending.thread_id = t.id
                          AND pending.state IN ('queued', 'running')
                  )
                  AND NOT EXISTS (
                        SELECT 1 FROM agent_goal_wakeups w
                        WHERE w.thread_id = t.id AND w.state = 'pending'
                  )
                  AND t.goal_updated_at > clock_timestamp() - make_interval(secs => $1)
                ORDER BY t.goal_updated_at
                LIMIT 200
                """,
                arm_after_seconds,
            )
            rearmed: list[str] = [str(row["id"]) for row in unparked]
            for row in rearm:
                # Idempotent: racing a live consumer costs one INSERT that does nothing.
                await _arm(
                    conn,
                    thread_id=str(row["thread_id"]),
                    goal_id=str(row["goal_id"]),
                    revision=int(row["goal_revision"]),
                    trigger="owner",
                    trigger_ref=f"recovery:{row['goal_revision']}",
                )
                rearmed.append(str(row["thread_id"]))
            # A queued round that no longer matches its goal can never be claimed and would make
            # its conversation look busy. The conversations first, in id order; one somebody
            # holds is left to the next pass.
            stale = await conn.fetch(
                f"""
                SELECT t.id FROM agent_threads t
                WHERE EXISTS (SELECT 1 FROM agent_jobs j WHERE {_STALE_ROUND_SQL})
                ORDER BY t.id
                FOR NO KEY UPDATE OF t SKIP LOCKED
                """
            )
            cancelled: list[Any] = []
            if stale:
                cancelled = await conn.fetch(
                    f"""
                    UPDATE agent_jobs j
                    SET state = 'cancelled', cancel_requested = TRUE,
                        terminal_resume_pending = TRUE, updated_at = NOW()
                    FROM agent_threads t
                    WHERE {_STALE_ROUND_SQL} AND t.id = ANY($1::text[])
                    RETURNING j.thread_id, t.goal_state, t.goal_id, t.goal_revision
                    """,
                    [row["id"] for row in stale],
                )
            for row in cancelled:
                if row["goal_state"] != "active" or row["goal_id"] is None:
                    continue
                # Only the round was stale: the goal still needs a decision.
                await _arm(
                    conn,
                    thread_id=str(row["thread_id"]),
                    goal_id=str(row["goal_id"]),
                    revision=int(row["goal_revision"]),
                    trigger="owner",
                    trigger_ref=f"stale-round:{row['goal_revision']}",
                )
                rearmed.append(str(row["thread_id"]))
            stalled = await conn.fetch(
                """
                SELECT t.id
                FROM agent_threads t
                WHERE t.goal_state = 'active' AND t.goal_objective IS NOT NULL
                  AND NOT EXISTS (
                        SELECT 1 FROM agent_jobs pending
                        WHERE pending.thread_id = t.id
                          AND pending.state IN ('queued', 'running')
                  )
                  AND NOT EXISTS (
                        SELECT 1 FROM agent_goal_wakeups w
                        WHERE w.thread_id = t.id AND w.state = 'pending'
                  )
                  AND t.goal_updated_at < clock_timestamp() - make_interval(secs => $1)
                ORDER BY t.goal_updated_at
                LIMIT 200
                FOR UPDATE OF t SKIP LOCKED
                """,
                stalled_after_seconds,
            )
            stalled_ids = [str(row["id"]) for row in stalled]
            if stalled_ids:
                await conn.execute(
                    PAUSE_GOALS_SQL,
                    stalled_ids,
                    "scheduling_failed",
                    "the platform stopped scheduling this goal and could not "
                    "explain why; resume it to try again",
                )
        return {"rearmed": rearmed, "stalled": stalled_ids}


def _pause_detail(reason: str) -> str:
    """The words the owner reads for a pause."""
    return {
        "user": "paused by the user",
        "fork": "copied from another conversation; resume it to start working",
        "needs_input": "the agent stopped and asked for input",
        "round_limit": "the goal reached the round limit its owner set",
        "execution_failed": "the automatic round that was running did not finish",
        "cancelled": "the automatic round was cancelled",
        "report_invalid": "the agent's completion report could not be read",
        "report_unavailable": "the agent's final message could not be read",
        "runtime_unsupported": "this session's runtime cannot report goal progress",
        "context_lost": "the conversation's session is gone",
        "access_denied": "this conversation no longer has access to its repository",
        "quota_unavailable": "the account's inference quota is not available",
        "scheduling_failed": "the platform could not schedule the next round",
        "archived": "the conversation was archived",
    }.get(reason, reason)


def _action_columns(
    action: GoalAction,
    pause_reason: GoalPauseReason | None,
    pause_detail: str | None,
    completed_by_job_id: str | None,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """The state columns one of the decision's actions implies.

    A ``None`` state leaves the row's alone: rewriting ``active`` would lose an owner's
    concurrent pause.
    """
    if action.kind == "pause":
        reason = pause_reason or action.reason
        detail = (pause_detail or action.message or _pause_detail(reason or ""))[:MAX_REASON_CHARS]
        return "paused", reason, detail, None, None
    if action.kind == "complete":
        return (
            "complete",
            None,
            None,
            action.completion_basis or "model_reported",
            completed_by_job_id,
        )
    return None, None, None, None, None


#: One obligation, inserted once: the unique index covers ``pending`` rows only, so a processed
#: one does not block a new event of the same name.
_ARM_SQL = """
INSERT INTO agent_goal_wakeups
    (id, thread_id, goal_id, revision, trigger, trigger_ref)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT (thread_id, trigger, trigger_ref) WHERE state = 'pending'
DO NOTHING
RETURNING id
"""


async def _arm(
    conn: Any,
    *,
    thread_id: str,
    goal_id: str | None,
    revision: int,
    trigger: str,
    trigger_ref: str,
) -> str | None:
    """Insert one scheduling obligation, or nothing when it already exists."""
    return await conn.fetchval(
        _ARM_SQL,
        uuid.uuid4().hex,
        thread_id,
        goal_id,
        revision,
        trigger,
        trigger_ref,
    )

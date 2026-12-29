"""A claimed attempt's heartbeat, transitions and cancellation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.execution import CANCELLED, QUEUED, RUNNING, TERMINAL_STATES
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_STOPPED
from cloud_agent.ports.attempt_commands import AttemptCommands
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import arm_stopped_turn_wakeup, goal_after_terminal
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.jobs import fail_discontinuous_follow_ups, lock_conversation_by_job
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.turn_ledger import Finished, end_turns
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase

if TYPE_CHECKING:
    from cloud_agent.domain.goals import GoalReportEnvelope


class LifecycleMixin(AttemptCommandsBase, AttemptCommands):
    """Heartbeat, transition and cancel attempts."""

    @override
    async def heartbeat(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        lease_ttl_seconds: float,
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_live_attempt(conn, attempt_id, lease_generation):
                return {"ok": False}
            job_id = await conn.fetchval(
                f"""
                UPDATE agent_attempts a
                SET lease_expires_at = clock_timestamp() + make_interval(secs => $3)
                WHERE {leased_attempt_sql("$1", "$2")}
                  AND {LIVE_ATTEMPT_HOST}
                RETURNING a.job_id
                """,
                attempt_id,
                lease_generation,
                lease_ttl_seconds,
            )
            if job_id is None:
                return {"ok": False}
            row = await conn.fetchrow(
                "SELECT state, cancel_requested FROM agent_jobs WHERE id = $1", job_id
            )
        return {
            "ok": True,
            "job_id": job_id,
            "state": row["state"],
            "cancel_requested": row["cancel_requested"],
        }

    @override
    async def transition(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        from_states: tuple[str, ...],
        to_state: str,
        detail: str | None = None,
        base_sha: str | None = None,
        goal_envelope: GoalReportEnvelope | None = None,
        terminals_left: bool = False,
    ) -> bool:
        if goal_envelope is not None and to_state not in TERMINAL_STATES:
            # Nothing clears a report when a turn goes back to the queue.
            raise ValueError(f"a turn moved to {to_state} cannot have a goal report")
        if to_state not in TERMINAL_STATES:
            raise ValueError(f"a turn does not end {to_state}")
        async with self._pool.acquire() as conn, conn.transaction():
            # Attempt, conversation, jobs: the end of the turn can pause this conversation's goal.
            # Without the explicit first lock, a concurrent abort and the job UPDATE can each hold
            # the row the other needs.
            if not await self._lock_live_attempt(conn, attempt_id, lease_generation):
                return False
            await lock_conversation_by_job(conn, job_id=job_id)
            ended = await end_turns(
                conn,
                Finished(
                    job_id=job_id,
                    attempt_id=attempt_id,
                    lease_generation=lease_generation,
                    from_states=from_states,
                    state=to_state,
                    detail=detail,
                    base_sha=base_sha,
                    goal_report=goal_envelope,
                    terminals_left=terminals_left,
                ),
            )
        return ended is not None

    @override
    async def request_cancel(self, *, job_id: str, user_id: str | None = None) -> str | None:
        async with self._pool.acquire() as conn, conn.transaction():
            # Conversation first: cancelling a queued automatic round pauses its goal, which
            # writes ``agent_threads``.
            await lock_conversation_by_job(conn, job_id=job_id)
            row = await conn.fetchrow(
                "SELECT state, thread_id FROM agent_jobs WHERE id = $1 "
                "AND ($2::text IS NULL OR user_id = $2) FOR NO KEY UPDATE",
                job_id,
                user_id,
            )
            if row is None:
                return None
            state = row["state"]
            if state in (QUEUED, RUNNING):
                # The owner's waiting messages wait too: the turn after this one is theirs to
                # start, not the queue's.
                await conn.execute(PAUSE_QUEUE_SQL, [row["thread_id"]], QUEUE_PAUSED_STOPPED)
                await arm_stopped_turn_wakeup(conn, thread_id=row["thread_id"], job_id=job_id)
            if state == QUEUED:
                await conn.execute(
                    "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE, "
                    "terminal_resume_pending = TRUE, updated_at = NOW() WHERE id = $1",
                    job_id,
                )
                # An automatic round's goal stops in the same transaction.
                await goal_after_terminal(
                    conn,
                    job_id=job_id,
                    thread_id=row["thread_id"],
                    state=CANCELLED,
                    detail="the automatic round was cancelled before it ran",
                )
                await fail_discontinuous_follow_ups(conn, parent_job_id=job_id)
                return CANCELLED
            if state == RUNNING:
                # No goal write: the wakeup above decides once the turn has ended.
                await conn.execute(
                    "UPDATE agent_jobs SET cancel_requested = TRUE, updated_at = NOW() "
                    "WHERE id = $1",
                    job_id,
                )
            return state

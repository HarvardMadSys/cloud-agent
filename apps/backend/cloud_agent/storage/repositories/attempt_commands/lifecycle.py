"""A claimed attempt's heartbeat, transitions and cancellation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

import asyncpg

from cloud_agent.domain.conversation_refusals import TurnNotSettled
from cloud_agent.domain.execution import CANCELLED, QUEUED, RUNNING, TERMINAL_STATES
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_STOPPED
from cloud_agent.ports.attempt_commands import AttemptCommands
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import (
    arm_finish_wakeup,
    arm_stopped_turn_wakeup,
    goal_after_terminal,
)
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST, release_host_slot
from cloud_agent.storage._sql.jobs import (
    fail_discontinuous_follow_ups,
    fail_unrunnable_follow_ups,
    lock_conversation_by_job,
)
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.residency_ends import (
    ended_detail,
    release_due_residencies,
    say_chat_lost,
)
from cloud_agent.storage._sql.sandbox import release_restore
from cloud_agent.storage._sql.sandbox_transitions import (
    TRANSITION_GROUP_SQL,
    TRANSITION_MEMBERS_SQL,
)
from cloud_agent.storage._sql.trajectory_events import record_end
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
        async with self._pool.acquire() as conn, conn.transaction():
            # Attempt, conversation, jobs: the terminal sweep below can pause this
            # conversation's goal. Without the explicit first lock, a concurrent abort and the
            # job UPDATE can each hold the row the other needs.
            if not await self._lock_live_attempt(conn, attempt_id, lease_generation):
                return False
            await lock_conversation_by_job(conn, job_id=job_id)
            # A success without the native turn ordinal settlement assigns is a protocol
            # violation, which the schema refuses.
            try:
                updated = await self._transition_job(
                    conn,
                    job_id=job_id,
                    attempt_id=attempt_id,
                    lease_generation=lease_generation,
                    from_states=from_states,
                    to_state=to_state,
                    detail=detail,
                    base_sha=base_sha,
                )
            except asyncpg.CheckViolationError as exc:
                if "native_turn" not in str(exc):
                    raise
                raise TurnNotSettled from exc
            if updated is None:
                return False
            if goal_envelope is not None:
                # One commit, or the goal decision would judge the turn without its report.
                await conn.execute(
                    """
                    UPDATE agent_jobs
                    SET goal_report_parse = $2, goal_report_outcome = $3,
                        goal_report_reason = $4, goal_report_detail = $5,
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    job_id,
                    goal_envelope.parse_result,
                    goal_envelope.outcome,
                    goal_envelope.reason,
                    goal_envelope.detail,
                )
            if to_state in TERMINAL_STATES:
                # A turn that ends while its attempt was recreating the group admitted
                # nothing: hand the group back to its checkpoint first, so the backstop below
                # does not read the missing container as lost context.
                thread_id = updated["thread_id"]
                await release_restore(
                    conn, attempt_id, detail or "turn ended during sandbox restore"
                )
                # Close the retained-sandbox turn boundary in the job outcome's transaction.
                # Finishing before settlement is either an admitted, ambiguous turn (LOST) or
                # a pre-admission failure, which leaves the chat its context. Also the crash
                # backstop: the reaper no longer visits a terminal job's ``active_attempt_id``.
                member = await conn.fetchrow(
                    TRANSITION_MEMBERS_SQL, job_id, attempt_id, thread_id, detail
                )
                context_lost = member is not None and member["context_status"] == "lost"
                if member is not None:
                    await conn.execute(
                        TRANSITION_GROUP_SQL,
                        member["sandbox_id"],
                        bool(member["settled"]),
                        context_lost,
                        thread_id,
                    )
                # Before the chat's next turn can be claimed, which must not borrow the process.
                await release_due_residencies(conn, thread_id)
                if context_lost:
                    await conn.execute(
                        "UPDATE agent_attempts SET context_status = 'lost' WHERE id = $1",
                        attempt_id,
                    )
                    await say_chat_lost(conn, job_id)
                    await fail_unrunnable_follow_ups(conn, thread_id=thread_id)
                finished = await conn.fetchrow(
                    "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() "
                    "WHERE id = $1 AND status = 'running' RETURNING host_id",
                    attempt_id,
                )
                # Only the call that closed the attempt gives its slot back.
                if finished is not None:
                    await release_host_slot(conn, finished["host_id"])
                    await record_end(conn, attempt_id)
                await conn.execute(
                    "UPDATE agent_jobs SET terminal_resume_pending = $2 WHERE id = $1",
                    job_id,
                    terminals_left,
                )
                if not context_lost:
                    await fail_discontinuous_follow_ups(conn, parent_job_id=job_id)
                await arm_finish_wakeup(conn, updated, job_id=job_id)
        return True

    @staticmethod
    async def _transition_job(
        conn: Any,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        from_states: tuple[str, ...],
        to_state: str,
        detail: str | None,
        base_sha: str | None,
    ) -> Any:
        """The fenced job UPDATE behind :meth:`transition`; ``None`` when fenced out."""
        return await conn.fetchrow(
            f"""
            UPDATE agent_jobs j
            SET state = $4,
                detail = {ended_detail("$4", "$5")},
                base_sha = COALESCE(j.base_sha, $7),
                updated_at = NOW()
            WHERE j.id = $1
              AND j.state = ANY($3::text[])
              AND j.current_attempt_id = $2
              AND EXISTS (
                    SELECT 1 FROM agent_attempts a
                    WHERE {leased_attempt_sql("$2", "$6")}
              )
            RETURNING j.id, j.thread_id, j.goal_id, j.goal_revision,
                      j.turn_source, j.parent_job_id
            """,
            job_id,
            attempt_id,
            list(from_states),
            to_state,
            detail,
            lease_generation,
            base_sha,
        )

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

"""A claimed attempt's heartbeat, transitions and cancellation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import CANCELLED, QUEUED, RUNNING
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_STOPPED
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import arm_stopped_turn_wakeup
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.jobs import lock_conversation_by_job
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.turn_ledger import Finished, StoppedInQueue, end_turns
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase

if TYPE_CHECKING:
    from cloud_agent.domain.goals import GoalReportEnvelope


class LifecycleMixin(AttemptCommandsBase):
    """Heartbeat, transition and cancel attempts."""

    async def heartbeat(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        lease_ttl_seconds: float,
    ) -> dict[str, Any]:
        """Extend a live lease and report cancellation, fenced by generation.

        Returns ``{"ok": False}`` when the attempt is no longer the owner
        (superseded, finished, or generation mismatch) — the worker must stop
        immediately. On success also returns ``cancel_requested`` so workers
        learn about cancellation without extra polling.

        The machine the attempt runs on must also still be enrolled. The
        worker token proves only the fence, and outlives the host credential
        it was issued under; without this predicate a removed host could keep
        its leases — and with them everything they renew — alive forever.
        """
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

    async def transition(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        to_state: str,
        detail: str | None = None,
        base_sha: str | None = None,
        uploads: int | None = None,
        goal_envelope: GoalReportEnvelope | None = None,
        terminals_left: bool = False,
    ) -> bool:
        """End a job and close its attempt (``finished``), fenced by its live lease.

        ``to_state`` is terminal, or this raises ``ValueError``. Returns False
        when the caller lost the lease or the job no longer runs under it —
        the caller must stop.

        ``goal_envelope`` is how the turn's final message read, and it is
        stored with the terminal state *and* the scheduling obligation it
        implies, in one transaction: either the turn ended and the goal was told
        to look at itself, or neither happened and the finish is retried.

        ``uploads`` is the number of the host's last upload of records: the log
        says so if that one never came.

        ``terminals_left`` says that the turn's terminals could not be resumed:
        the terminal replay does it later.

        ``base_sha`` fills in the commit the worker resolved, and only when the
        job does not already have one: an owner who pinned a commit must get a
        patch against *that* commit, so a worker may report the base it used
        but never overwrite the base it was given.

        Raises :class:`~cloud_agent.domain.conversation_refusals.TurnNotSettled`
        for a ``succeeded`` transition on a turn that never settled its native
        context: the schema refuses the row, and nothing is written.
        """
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
                    state=to_state,
                    detail=detail,
                    base_sha=base_sha,
                    uploads=uploads,
                    goal_report=goal_envelope,
                    terminals_left=terminals_left,
                ),
            )
        return ended is not None

    async def request_cancel(self, *, job_id: str, user_id: str | None = None) -> str | None:
        """Request cancellation; returns the job's resulting state.

        Queued jobs cancel immediately. Running jobs get the flag
        set — the worker observes it on its next event upload or heartbeat,
        whichever answers first, and performs the fenced transition. Terminal
        jobs are a no-op. ``user_id`` scopes the cancel to the owner. Returns
        ``None`` for an unknown job.

        Cancelling a queued or running turn also pauses the conversation's
        pending messages, if it has any, with the reason ``stopped``. An active
        goal pauses once the turn has ended, unless its owner writes or resumes
        it after this call.
        """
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
                await end_turns(conn, StoppedInQueue(job_id, row["thread_id"]))
                return CANCELLED
            if state == RUNNING:
                # No goal write: the wakeup above decides once the turn has ended.
                await conn.execute(
                    "UPDATE agent_jobs SET cancel_requested = TRUE, updated_at = NOW() "
                    "WHERE id = $1",
                    job_id,
                )
            return state

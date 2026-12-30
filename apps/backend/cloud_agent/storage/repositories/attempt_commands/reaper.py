"""Reaping attempts whose lease lapsed."""

from __future__ import annotations

from typing import Any

import asyncpg

from cloud_agent.storage._sql.turn_ledger import (
    RUNNING_TURN_SQL,
    LeaseExpired,
    end_attempt,
    running_turn,
)
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase, logger
from cloud_agent_shared.log_context import bind

#: The action of an attempt whose turn had already moved on.
_CLOSED_STALE = "closed_stale"


async def _lock_expired_attempt(conn: Any, attempt_id: int) -> Any | None:
    """Lock the attempt, its job and its conversation, if it is still expired."""
    return await conn.fetchrow(
        f"""
        SELECT a.id AS attempt_id, a.job_id, j.thread_id, a.host_id,
               j.state, {RUNNING_TURN_SQL}, j.current_attempt_id,
               member.sandbox_id, member.active_attempt_id AS member_attempt_id,
               member.admitted_job_id, member.last_settled_job_id,
               -- One that the platform aborted before the agent started is free.
               (SELECT count(*) FROM agent_attempts ran
                WHERE ran.job_id = a.job_id AND ran.status <> 'aborted') AS attempts
        FROM agent_attempts a
        JOIN agent_jobs j ON j.id = a.job_id
        JOIN agent_threads t ON t.id = j.thread_id
        LEFT JOIN (
            agent_thread_sandbox_memberships member
            JOIN agent_sandboxes sandbox
              ON sandbox.id = member.sandbox_id
        ) ON member.thread_id = j.thread_id
        WHERE a.id = $1 AND a.status = 'running' AND a.lease_expires_at < clock_timestamp()
        -- All in one statement, so SKIP LOCKED leaves a conversation somebody is pausing
        -- for the next pass instead of waiting on a row that waits on this one.
        FOR UPDATE OF a SKIP LOCKED
        FOR NO KEY UPDATE OF j, t SKIP LOCKED
        """,
        attempt_id,
    )


class ReaperMixin(AttemptCommandsBase):
    """Close attempts whose lease expired."""

    async def reap_expired(self, *, max_attempts: int = 3) -> list[dict[str, Any]]:
        """Close expired attempts and requeue (or fail) their jobs.

        For each expired ``running`` attempt: mark it ``superseded``, append an
        ``attempt_superseded`` control event, then decide the job's fate —
        requeue while attempts remain, ``cancelled`` if cancellation was
        pending, ``failed`` once ``max_attempts`` is exhausted. A job that
        settled never runs again: it ends as its host had decided, or fails if
        the host did not say. Returns a summary per reaped attempt.

        Each attempt is reaped in a transaction of its own. One the database
        refuses -- a deadlock against a live writer -- stays expired for the
        next pass, instead of taking back every attempt this pass closed. The
        jobs of those that committed have their streams woken to read the
        control event, once the pass has given its connection back.
        """
        actions: list[dict[str, Any]] = []
        try:
            async with self._pool.acquire() as conn:
                expired = await conn.fetch(
                    "SELECT id FROM agent_attempts "
                    "WHERE status = 'running' AND lease_expires_at < clock_timestamp() ORDER BY id"
                )
                for candidate in expired:
                    with bind(attempt_id=candidate["id"]):
                        try:
                            async with conn.transaction():
                                action = await self._reap_attempt(
                                    conn, attempt_id=candidate["id"], max_attempts=max_attempts
                                )
                        except asyncpg.PostgresError:
                            logger.warning(
                                "agent_attempt_reap_failed",
                                exc_info=True,
                                extra={
                                    "event": "agent_attempt_reap_failed",
                                    "attempt_id": candidate["id"],
                                },
                            )
                            continue
                        if action is not None:
                            actions.append(action)
        finally:
            if actions:
                await self._wakes.committed(job_events=[action["job_id"] for action in actions])
        return actions

    async def _reap_attempt(
        self, conn: Any, *, attempt_id: int, max_attempts: int
    ) -> dict[str, Any] | None:
        """Reap one expired attempt inside the caller's transaction.

        ``None`` when it is no longer expired and running, or a writer holds
        its attempt, job or conversation: the next pass looks again.
        """
        row = await _lock_expired_attempt(conn, attempt_id)
        if row is None:
            return None
        ended = await end_attempt(
            conn,
            LeaseExpired(
                job_id=row["job_id"],
                attempt_id=attempt_id,
                thread_id=row["thread_id"],
                host_id=row["host_id"],
                attempts=row["attempts"],
                max_attempts=max_attempts,
                state=row["state"],
                turn=running_turn(row),
                current_attempt_id=row["current_attempt_id"],
                sandbox_id=row["sandbox_id"],
                member_attempt_id=row["member_attempt_id"],
                admitted_job_id=row["admitted_job_id"],
                last_settled_job_id=row["last_settled_job_id"],
            ),
        )
        action: dict[str, Any] = {
            "job_id": ended.job_id,
            "attempt_id": attempt_id,
            "action": ended.state or _CLOSED_STALE,
        }
        if ended.cleanup_residency is not None:
            action["cleanup_residency"] = ended.cleanup_residency
        return action

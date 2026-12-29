"""Stopping every piece of one owner's work, as deleting a conversation stops its own.

Nothing is deleted, hidden or archived. Running turns reach their terminal state at their worker's
next heartbeat, a released residency's host closes its member process, and a late result of an
environment run is fenced. The caller ends the terminals, which belong to a sandbox group, through
the group's sandbox manager.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.pending_messages import QUEUE_PAUSED_STOPPED
from cloud_agent.domain.sandbox_group import GroupState, sql_list
from cloud_agent.storage._sql.goals import PAUSE_GOALS_SQL
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.residency_ends import ACCESS_ENDED, end_residencies
from cloud_agent.storage._sql.sandbox import lock_memberships

if TYPE_CHECKING:
    import asyncpg

#: The goal pause detail an owner reads after losing access.
ACCESS_ENDED_DETAIL = "Agent access ended for this account; resume the goal once it is restored"


#: The owner's groups that may still hold processes, and only those whose every member is the
#: owner's: another owner's member is never touched. ``workspace_id`` is the member chat the
#: sandbox manager addresses the group by: one its host knows, if there is one. A host knows no
#: member without a slot (a failed Fork, a deleted chat), nor the child of a Fork in progress.
OWNED_LIVE_GROUPS_SQL = f"""
SELECT g.id AS sandbox_id, g.host, (array_agg(m.thread_id ORDER BY
      (m.resident_slot_id IS NOT NULL
       AND (m.thread_id = g.origin_thread_id OR m.native_session_id IS NOT NULL)) DESC,
      m.thread_id))[1] AS workspace_id
FROM agent_sandboxes g
JOIN agent_thread_sandbox_memberships m ON m.sandbox_id = g.id
WHERE g.user_id = $1 AND g.state IN {sql_list(GroupState.STARTING, GroupState.RUNNING)}
  AND NOT EXISTS (
      SELECT 1 FROM agent_thread_sandbox_memberships other
      JOIN agent_threads t ON t.id = other.thread_id
      WHERE other.sandbox_id = g.id AND t.user_id <> $1
  )
GROUP BY g.id, g.host
ORDER BY g.id
"""


class PostgresOwnerWorkRepository:
    """Ends one owner's queued, running and resident work."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def end_owner_work(self, user_id: str) -> dict[str, Any]:
        """Cancel queued turns, ask running ones to stop and release residencies.

        Returns ``cancelled`` and ``stopping`` job counts and the
        ``released_residencies`` whose processes the caller closes.
        """
        # Lock order is conversation deletion's: the owner's conversations in id
        # order, then their turns, then their memberships in thread order.
        async with self._pool.acquire() as conn, conn.transaction():
            thread_ids = [
                row["id"]
                for row in await conn.fetch(
                    "SELECT id FROM agent_threads WHERE user_id = $1 ORDER BY id FOR NO KEY UPDATE",
                    user_id,
                )
            ]
            cancelled = await conn.fetch(
                "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE, "
                "terminal_resume_pending = TRUE, updated_at = NOW() "
                "WHERE user_id = $1 AND state = 'queued' RETURNING id",
                user_id,
            )
            stopping = await conn.fetch(
                "UPDATE agent_jobs SET cancel_requested = TRUE, stop_reason = $2, "
                "updated_at = NOW() "
                "WHERE user_id = $1 AND state = 'running' AND NOT cancel_requested RETURNING id",
                user_id,
                ACCESS_ENDED,
            )
            await conn.execute(PAUSE_QUEUE_SQL, thread_ids, QUEUE_PAUSED_STOPPED)
            await conn.execute(PAUSE_GOALS_SQL, thread_ids, "access_denied", ACCESS_ENDED_DETAIL)
            await lock_memberships(conn, thread_ids)
            await conn.execute(
                "UPDATE agent_environment_runs SET cancel_requested = TRUE, "
                "cleanup_complete = (host IS NULL), state = 'cancelled', finished_at = NOW(), "
                "updated_at = NOW() WHERE user_id = $1 AND state IN ('queued', 'running')",
                user_id,
            )
            await conn.execute(
                "UPDATE agent_environment_action_runs SET state = 'stopped', updated_at = NOW() "
                "WHERE user_id = $1 AND state NOT IN "
                "('succeeded', 'failed', 'closed', 'cancelled', 'stopped', 'unknown')",
                user_id,
            )
            ended = await end_residencies(conn, thread_ids)
            groups = await conn.fetch(OWNED_LIVE_GROUPS_SQL, user_id)
            running = await conn.fetchval(
                "SELECT count(*) FROM agent_jobs WHERE user_id = $1 AND state = 'running'",
                user_id,
            )
        return {
            "cancelled": len(cancelled),
            "stopping": len(stopping),
            "running": int(running),
            "released_residencies": ended.released,
            "stopping_turns": ended.stopping,
            "groups": [dict(row) for row in groups],
        }

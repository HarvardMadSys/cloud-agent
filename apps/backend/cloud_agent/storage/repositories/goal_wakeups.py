"""The durable queue of goals that need to be looked at.

A wakeup is an obligation to decide, never an authorization to run. It names the goal identity
and revision it was created for, and a consumer that finds either has moved discards it. That
makes the queue safe to replay after a crash, and keeps a cancelled or replaced goal from being
resurrected by a wakeup that outlived it.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.storage._sql.chats_to_advance import (
    DUE_WAKEUP_SQL,
    GOALS_BY_OWNER_SQL,
    TIME_TO_JUDGE_SQL,
    UNLEASED_WAKEUP_SQL,
    goals_with_room_sql,
)
from cloud_agent.storage._sql.queue_figures import queue_figures_sql

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import datetime

    import asyncpg


_WAKEUP_COLUMNS = (
    "id, thread_id, goal_id, revision, trigger, trigger_ref, state, "
    "waiting_job_id, attempts, detail, lease_owner, lease_expires_at, "
    "not_before, created_at, updated_at"
)


# The longest due first: one that is put back again and again must not come before the others of
# its chat each time.
#
# A CTE, because PostgreSQL may run a subquery of ``IN`` once per row of the table. Each run would
# lease the next wakeup, more than the caller asked for and handles.
_CLAIM_SQL = f"""
WITH due AS MATERIALIZED (
    SELECT w.id FROM agent_goal_wakeups w
    WHERE {DUE_WAKEUP_SQL}
      AND w.thread_id = $4
      AND ($5::timestamptz IS NULL OR w.updated_at <= $5)
    ORDER BY w.not_before, w.created_at
    LIMIT $3
    FOR UPDATE SKIP LOCKED
)
UPDATE agent_goal_wakeups
SET lease_owner = $1, lease_expires_at = clock_timestamp() + make_interval(secs => $2),
    attempts = attempts + 1, updated_at = NOW()
WHERE id IN (SELECT id FROM due)
RETURNING {_WAKEUP_COLUMNS}
"""

#: ``$1`` is the limit on queued turns per user, 0 for none. A wakeup is due if the sweep would come
#: to its chat. It is written when it is armed, put back or let go by the turn it waited behind, so
#: it is due from then, or from the time a failure put it off to. A goal is given up by pausing it,
#: and its wakeup is then over.
WAKEUP_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.GOAL_WAKEUPS,
    f"""{GOALS_BY_OWNER_SQL}
    SELECT CASE WHEN $1::bigint <= 0 OR w.thread_id IN ({goals_with_room_sql("$1")})
                THEN GREATEST(w.not_before, w.updated_at, w.lease_expires_at)
           END AS due_since,
           FALSE AS given_up
    FROM agent_goal_wakeups w WHERE {DUE_WAKEUP_SQL}
    UNION ALL
    SELECT NULL, FALSE FROM agent_goal_wakeups w
    WHERE w.state = 'pending' AND {UNLEASED_WAKEUP_SQL} AND NOT ({TIME_TO_JUDGE_SQL})
    UNION ALL
    SELECT NULL, TRUE FROM agent_threads
    WHERE goal_pause_reason = 'scheduling_failed' AND goal_state = 'paused' AND deleted_at IS NULL
    """,
)


@asynccontextmanager
async def caller_transaction(pool: asyncpg.Pool, conn: Any | None) -> AsyncIterator[Any]:
    """The caller's connection, or one with a transaction of its own."""
    if conn is not None:
        yield conn
        return
    async with pool.acquire() as own, own.transaction():
        yield own


async def _lock_live_wakeup(conn: Any, wakeup_id: str, lease_owner: str) -> bool:
    """Lock first so expiry is evaluated after any row-lock wait."""
    locked = await conn.fetchval(
        "SELECT id FROM agent_goal_wakeups "
        "WHERE id = $1 AND state = 'pending' AND lease_owner = $2 FOR UPDATE",
        wakeup_id,
        lease_owner,
    )
    if locked is None:
        return False
    return bool(
        await conn.fetchval(
            "SELECT lease_expires_at > clock_timestamp() FROM agent_goal_wakeups WHERE id = $1",
            wakeup_id,
        )
    )


class PostgresGoalWakeupRepository:
    """The pending-advance queue behind one conversation's goal.

    It is apart from ``Storage.goals`` because its lifecycle is another: the goal is what the
    conversation works toward, a wakeup is the obligation to look at it, and only that is consumed.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Any]:
        """One transaction, over one connection, for a whole decision.

        The controller holds this across "read the goal under its lock → create
        the round → mark the wakeup processed". Anything less and a crash
        between the last two leaves either a round nobody accounted for or a
        pending wakeup that would create a second one.

        It is on this repository because every method here takes the connection it
        produces: the queue is the only subject whose work spans a transaction
        the caller owns end to end.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            yield conn

    async def claim_wakeups(
        self,
        *,
        thread_id: str,
        limit: int = 8,
        unchanged_since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Lease and return up to ``limit`` of the chat's due wakeups, the longest due first.

        The lease lasts two minutes. The decision under it commits in one
        transaction, but its consumer may first ask the account directory and
        GitHub whether the owner and the repository still allow the work, so a
        lease can be held across network calls. Each claim spends one attempt,
        which stays spent only if the consumer backs off or its lease expires.
        One put back by a backoff is due from its retry time.

        ``unchanged_since`` leaves out what was armed or put back after it. A caller
        that claims one at a time gives its first claim's ``updated_at``, so it
        takes only what was already due when it began.
        """
        lease = (uuid.uuid4().hex, 120.0, limit)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(_CLAIM_SQL, *lease, thread_id, unchanged_since)
        return [dict(row) for row in rows]

    async def release_wakeup(
        self,
        *,
        wakeup_id: str,
        waiting_job_id: str | None = None,
        retry_in_seconds: float | None = None,
        detail: str | None = None,
        conn: Any | None = None,
        lease_owner: str | None = None,
        restore_attempt: bool = False,
    ) -> None:
        """Give a lease back, optionally parking it behind a turn.

        Parking is not a failure: "a person's turn is already waiting, judge
        this again when it ends" is the ordinary answer, and the turn's finish
        will clear ``waiting_job_id``. ``retry_in_seconds`` is for the other
        case — a temporary scheduling failure — and it defers the row's
        ``not_before`` rather than its lease, so a backoff and a dead worker's
        expiry never look alike. The caller bounds it by the
        ``goals.wakeup_backoff_max_seconds`` setting. ``lease_owner`` fences a
        consumer's write.

        Only a backoff keeps the attempt its claim spent. A release without
        ``retry_in_seconds`` gives it back, so a goal that waited behind its
        owner's turns still has its retries for a real failure;
        ``restore_attempt`` gives it back for a backoff that is not the
        wakeup's failure either, such as an access-service outage.
        """
        # ``attempts`` counts failures: every release that is not a backoff gives one back.
        restore = restore_attempt or retry_in_seconds is None
        async with caller_transaction(self._pool, conn) as own:
            if lease_owner is not None and not await _lock_live_wakeup(own, wakeup_id, lease_owner):
                return
            await own.execute(
                """
                UPDATE agent_goal_wakeups
                SET lease_owner = NULL, lease_expires_at = NULL,
                    waiting_job_id = COALESCE($2, waiting_job_id),
                    detail = COALESCE($3, detail),
                    not_before = CASE WHEN $4::double precision IS NULL THEN not_before
                                      ELSE clock_timestamp() + make_interval(secs => $4) END,
                    attempts = GREATEST(attempts - CASE WHEN $6 THEN 1 ELSE 0 END, 0),
                    updated_at = NOW()
                WHERE id = $1 AND state = 'pending'
                  AND ($5::text IS NULL OR (lease_owner = $5 AND lease_expires_at > clock_timestamp()))
                """,
                wakeup_id,
                waiting_job_id,
                detail,
                retry_in_seconds,
                lease_owner,
                restore,
            )

    async def finish_wakeup(
        self,
        *,
        wakeup_id: str,
        detail: str | None = None,
        conn: Any | None = None,
        lease_owner: str | None = None,
    ) -> None:
        """Mark a wakeup processed; ``detail`` says what was decided.

        A refusal is terminal too: a goal that cannot be scheduled must be
        paused with a reason, not retried behind an "active" badge. The row
        stays as the audit record of what was decided.
        """
        async with caller_transaction(self._pool, conn) as own:
            if lease_owner is not None and not await _lock_live_wakeup(own, wakeup_id, lease_owner):
                return
            await own.execute(
                """
                UPDATE agent_goal_wakeups
                SET state = 'processed', lease_owner = NULL, lease_expires_at = NULL,
                    detail = COALESCE($2, detail), updated_at = NOW()
                WHERE id = $1
                """,
                wakeup_id,
                detail,
            )

    async def lock_wakeup(self, *, wakeup_id: str, lease_owner: str, conn: Any) -> bool:
        """Fence a goal mutation on its live wakeup lease under the caller's transaction.

        Call after locking the conversation, matching the goal-write lock order.
        Holding this row lock makes the decision and wakeup completion atomic
        against another consumer reclaiming an expired lease.
        Check the wall clock: NOW() stays fixed while a transaction waits for
        the conversation lock and can predate the lease's expiry.
        """
        return await _lock_live_wakeup(conn, wakeup_id, lease_owner)

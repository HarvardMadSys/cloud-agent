"""Postgres implementation of the durable goal-scheduling queue.

A wakeup says "this goal needs to be looked at". It names the goal identity and revision it was
created for, and a consumer that finds either has moved discards it, which makes the queue safe
to replay after a crash.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, override

from cloud_agent.ports.goal_wakeups import GoalWakeupRepository

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import datetime

    import asyncpg


_WAKEUP_COLUMNS = (
    "id, thread_id, goal_id, revision, trigger, trigger_ref, state, "
    "waiting_job_id, attempts, detail, lease_owner, lease_expires_at, "
    "not_before, created_at, updated_at"
)


# The longest due first: one that is put back again and again must not come before the others in
# every pass.
#
# A CTE, because PostgreSQL may run a subquery of ``IN`` once per row of the table. Each run would
# lease the next wakeup, more than the caller asked for and handles.
_CLAIM_SQL = f"""
WITH due AS MATERIALIZED (
    SELECT id FROM agent_goal_wakeups
    WHERE state = 'pending'
      AND waiting_job_id IS NULL
      AND not_before <= NOW()
      AND (lease_expires_at IS NULL OR lease_expires_at < clock_timestamp())
      AND ($4::text IS NULL OR thread_id = $4)
      AND ($5::timestamptz IS NULL OR updated_at <= $5)
    ORDER BY not_before, created_at
    LIMIT $3
    FOR UPDATE SKIP LOCKED
)
UPDATE agent_goal_wakeups
SET lease_owner = $1, lease_expires_at = clock_timestamp() + make_interval(secs => $2),
    attempts = attempts + 1, updated_at = NOW()
WHERE id IN (SELECT id FROM due)
RETURNING {_WAKEUP_COLUMNS}
"""

# While queued turns per user are limited: only as many of an owner's due wakeups as they have
# room for are candidates, or the others would fill every pass. Ordered by when each is due, so
# one a failure put back does not keep its owner's only place. The conditions are asked again of
# the locked row.
#
# Each list is read once, whatever plan PostgreSQL picks. In a join it can read one of them again
# for each row of the other, also with fresh statistics. So ``beside`` puts an owner's queued turns
# next to their wakeups in one list, and ``taken`` reads one candidate after the other by its key:
# LIMIT 1 keeps the conditions, whose index holds every pending wakeup, out of that read.
_CLAIM_WITHIN_LIMIT_SQL = f"""
WITH due AS (
    SELECT w.id, w.not_before, w.created_at, t.user_id,
           row_number() OVER (PARTITION BY t.user_id ORDER BY w.not_before, w.created_at) AS nth
    FROM agent_goal_wakeups w
    LEFT JOIN agent_threads t ON t.id = w.thread_id
    WHERE w.state = 'pending'
      AND w.waiting_job_id IS NULL
      AND w.not_before <= NOW()
      AND (w.lease_expires_at IS NULL OR w.lease_expires_at < clock_timestamp())
      AND ($5::timestamptz IS NULL OR w.updated_at <= $5)
), queued AS (
    SELECT user_id, count(*) AS turns FROM agent_jobs
    WHERE state = 'queued' AND EXISTS (SELECT 1 FROM due) GROUP BY user_id
), beside AS (
    SELECT id, not_before, created_at, nth, SUM(turns) OVER (PARTITION BY user_id) AS turns
    FROM (
        SELECT id, not_before, created_at, nth, user_id, 0 AS turns FROM due
        UNION ALL
        SELECT NULL, NULL, NULL, NULL, user_id, turns FROM queued
    ) of_one_owner
), taken AS MATERIALIZED (
    SELECT w.id
    FROM (
        SELECT id, not_before, created_at FROM beside
        WHERE nth <= $4::bigint - turns ORDER BY not_before, created_at
    ) candidate
    CROSS JOIN LATERAL (
        SELECT * FROM agent_goal_wakeups WHERE id = candidate.id LIMIT 1 FOR UPDATE SKIP LOCKED
    ) w
    WHERE w.state = 'pending'
      AND w.waiting_job_id IS NULL
      AND w.not_before <= NOW()
      AND (w.lease_expires_at IS NULL OR w.lease_expires_at < clock_timestamp())
      AND ($5::timestamptz IS NULL OR w.updated_at <= $5)
    ORDER BY candidate.not_before, candidate.created_at
    LIMIT $3
)
UPDATE agent_goal_wakeups
SET lease_owner = $1, lease_expires_at = clock_timestamp() + make_interval(secs => $2),
    attempts = attempts + 1, updated_at = NOW()
WHERE id IN (SELECT id FROM taken)
RETURNING {_WAKEUP_COLUMNS}
"""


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


class PostgresGoalWakeupRepository(GoalWakeupRepository):
    """The pending-advance queue behind one conversation's goal."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            yield conn

    @override
    async def claim_wakeups(
        self,
        *,
        thread_id: str | None = None,
        max_queued_turns_per_user: int = 0,
        limit: int = 8,
        unchanged_since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        lease = (uuid.uuid4().hex, 120.0, limit)
        async with self._pool.acquire() as conn:
            if max_queued_turns_per_user > 0 and thread_id is None:
                rows = await conn.fetch(
                    _CLAIM_WITHIN_LIMIT_SQL, *lease, max_queued_turns_per_user, unchanged_since
                )
            else:
                rows = await conn.fetch(_CLAIM_SQL, *lease, thread_id, unchanged_since)
        return [dict(row) for row in rows]

    @override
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

    @override
    async def finish_wakeup(
        self,
        *,
        wakeup_id: str,
        detail: str | None = None,
        conn: Any | None = None,
        lease_owner: str | None = None,
    ) -> None:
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

    @override
    async def lock_wakeup(self, *, wakeup_id: str, lease_owner: str, conn: Any) -> bool:
        return await _lock_live_wakeup(conn, wakeup_id, lease_owner)

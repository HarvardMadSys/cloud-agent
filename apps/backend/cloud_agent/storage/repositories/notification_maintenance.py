"""Postgres upkeep of the markers that change cursors read."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    import asyncpg

logger = get_logger(__name__)

# Each statement stamps the ids in one table that this Postgres cluster has not given out yet, and
# says how many it found and how many it stamped. A row that a statement can see was written by a
# finished transaction, whose id is below its snapshot's xmax, so on the cluster that wrote them no
# row matches. A row that another transaction holds is passed over, since that one mostly stamps it
# itself: a statement that never waits for a lock can be in no deadlock with a user's write.
_ADOPT_SQL = (
    """
    WITH ahead AS MATERIALIZED (
        SELECT kind,entity_id,change_xid FROM agent_notification_changes
        WHERE change_xid>=pg_snapshot_xmax(pg_current_snapshot())
    ), held AS MATERIALIZED (
        SELECT c.kind,c.entity_id FROM agent_notification_changes c
        JOIN ahead a USING (kind,entity_id) WHERE c.change_xid=a.change_xid
        FOR UPDATE OF c SKIP LOCKED
    ), adopted AS (
        UPDATE agent_notification_changes c SET change_xid=pg_current_xact_id()
        FROM held h WHERE c.kind=h.kind AND c.entity_id=h.entity_id
        RETURNING 1
    ) SELECT (SELECT count(*) FROM ahead) AS found,(SELECT count(*) FROM adopted) AS adopted
    """,
    """
    WITH ahead AS MATERIALIZED (
        SELECT user_id,floor_xid FROM agent_notification_change_floors
        WHERE floor_xid>=pg_snapshot_xmax(pg_current_snapshot())
    ), held AS MATERIALIZED (
        SELECT f.user_id FROM agent_notification_change_floors f
        JOIN ahead a USING (user_id) WHERE f.floor_xid=a.floor_xid
        FOR UPDATE OF f SKIP LOCKED
    ), adopted AS (
        UPDATE agent_notification_change_floors f SET floor_xid=pg_current_xact_id()
        FROM held h WHERE f.user_id=h.user_id
        RETURNING 1
    ) SELECT (SELECT count(*) FROM ahead) AS found,(SELECT count(*) FROM adopted) AS adopted
    """,
    """
    WITH ahead AS MATERIALIZED (
        SELECT kind,entity_id,change_xid FROM agent_admin_sandbox_changes
        WHERE change_xid>=pg_snapshot_xmax(pg_current_snapshot())
    ), held AS MATERIALIZED (
        SELECT c.kind,c.entity_id FROM agent_admin_sandbox_changes c
        JOIN ahead a USING (kind,entity_id) WHERE c.change_xid=a.change_xid
        FOR UPDATE OF c SKIP LOCKED
    ), adopted AS (
        UPDATE agent_admin_sandbox_changes c SET change_xid=pg_current_xact_id()
        FROM held h WHERE c.kind=h.kind AND c.entity_id=h.entity_id
        RETURNING 1
    ) SELECT (SELECT count(*) FROM ahead) AS found,(SELECT count(*) FROM adopted) AS adopted
    """,
    # This floor is compared with a cursor's xmin, so an older transaction that still runs must not
    # keep new cursors below it.
    """
    WITH ahead AS MATERIALIZED (
        SELECT id,floor_xid FROM agent_admin_sandbox_change_floor
        WHERE floor_xid>=pg_snapshot_xmax(pg_current_snapshot())
    ), held AS MATERIALIZED (
        SELECT f.id FROM agent_admin_sandbox_change_floor f
        JOIN ahead a USING (id) WHERE f.floor_xid=a.floor_xid
        FOR UPDATE OF f SKIP LOCKED
    ), adopted AS (
        UPDATE agent_admin_sandbox_change_floor f
        SET floor_xid=pg_snapshot_xmin(pg_current_snapshot())
        FROM held h WHERE f.id=h.id
        RETURNING 1
    ) SELECT (SELECT count(*) FROM ahead) AS found,(SELECT count(*) FROM adopted) AS adopted
    """,
)


async def _prune_notification_changes(conn: Any, *, limit: int) -> int:
    """Delete one batch and advance every affected owner's cursor floor."""
    async with conn.transaction(isolation="read_committed"):
        await conn.execute("SET LOCAL statement_timeout = '5s'")
        removed = await conn.fetchval(
            """
            WITH expired AS (
                SELECT kind,entity_id FROM agent_notification_changes
                WHERE changed_at<NOW()-interval '24 hours'
                ORDER BY changed_at LIMIT $1 FOR UPDATE SKIP LOCKED
            ), removed AS (
                DELETE FROM agent_notification_changes c USING expired e
                WHERE c.kind=e.kind AND c.entity_id=e.entity_id
                RETURNING c.user_id
            ), floors AS (
                INSERT INTO agent_notification_change_floors (user_id,floor_xid)
                SELECT user_id,pg_current_xact_id()
                FROM (SELECT DISTINCT user_id FROM removed) affected
                ORDER BY user_id
                ON CONFLICT (user_id) DO UPDATE SET floor_xid=EXCLUDED.floor_xid
                RETURNING user_id
            )
            SELECT count(*) FROM removed
            """,
            limit,
        )
    return 0 if removed is None else int(removed)


class PostgresNotificationMaintenanceRepository:
    """Retain notification markers without coupling cleanup to owner reads."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def adopt_restored_markers(self) -> bool:
        """Give markers from before a restore this cluster's transaction ids; whether all have one.

        A dump keeps the ids, and the cluster it is restored into counts from the start again. A
        floor ahead of every new cursor would refuse each of them until the count caught up.

        Each table has a transaction of its own, so one that fails undoes no other. ``False`` when
        another transaction held a row: it may have stamped the row, or left it for the next call.
        """
        found = adopted = 0
        async with self._pool.acquire() as conn:
            for statement in _ADOPT_SQL:
                async with conn.transaction(isolation="read_committed"):
                    # Four of these fit the deadline in ``workers.notification_maintenance``.
                    await conn.execute("SET LOCAL statement_timeout = '10s'")
                    row = await conn.fetchrow(statement)
                found += row["found"]
                adopted += row["adopted"]
        if found:
            logger.info(
                "agent_restored_markers_adopted",
                extra={
                    "event": "agent_restored_markers_adopted",
                    "found": found,
                    "adopted": adopted,
                },
            )
        return bool(adopted == found)

    async def prune_notification_changes(self, *, limit: int = 500) -> int:
        """Delete at most ``limit`` expired markers, and return how many."""
        if limit <= 0:
            raise ValueError("notification prune limit must be positive")
        async with self._pool.acquire() as conn:
            return await _prune_notification_changes(conn, limit=limit)

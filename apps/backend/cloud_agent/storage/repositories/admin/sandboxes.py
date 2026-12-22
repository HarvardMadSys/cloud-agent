"""Cross-user sandbox inventory using explicit, content-free projections."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.domain.cursors import encode_cursor
from cloud_agent.ports.admin_queries import AdminSandboxQueries
from cloud_agent.schemas.admin_sandboxes import (
    SANDBOX_TRAJECTORY_MEMBER_LIMIT,
    AdminSandboxCheckpoint,
    AdminSandboxDeletionAttempt,
    AdminSandboxDetail,
    AdminSandboxList,
    AdminSandboxMember,
    AdminSandboxTrajectoryEvent,
    AdminSandboxTrajectoryPage,
    SandboxCursor,
    SandboxStateFilter,
    SandboxTrajectoryCursor,
    sandbox_cursor_scope,
    sandbox_trajectory_cursor_scope,
)
from cloud_agent.storage._sql.admin_sandbox_inventory import (
    ADMIN_SANDBOX_COLUMNS_SQL,
    ADMIN_SANDBOX_JOINS_SQL,
    inventory_view,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage.repositories.admin.sandbox_inventory import PostgresAdminSandboxInventory

if TYPE_CHECKING:
    import asyncpg


class PostgresAdminSandboxQueries(AdminSandboxQueries):
    """Read one row per shared group, independent of job history."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the shared Agent database pool."""
        self._pool = pool
        self._inventory = PostgresAdminSandboxInventory(pool)

    @override
    @property
    def inventory(self) -> PostgresAdminSandboxInventory:
        return self._inventory

    @override
    async def list_running(self, *, cursor: SandboxCursor | None, limit: int) -> AdminSandboxList:
        # Include retained idle groups and paginate before joining their members.
        return await self.list_sandboxes(cursor=cursor, limit=limit, state="running")

    @override
    async def list_sandboxes(
        self,
        *,
        cursor: SandboxCursor | None,
        limit: int,
        state: SandboxStateFilter,
        include_archived: bool = False,
    ) -> AdminSandboxList:
        # Read a bounded lifecycle-filtered page with a matching count.
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            observed_at = await conn.fetchval("SELECT NOW()")
            total_count = await conn.fetchval(
                "SELECT COUNT(*) FROM agent_sandboxes "
                "WHERE ($1 = 'all' OR state = $1) AND ($2 OR archived_at IS NULL)",
                state,
                include_archived,
            )
            rows = await conn.fetch(
                f"""
                WITH page AS (
                    SELECT g.*
                    FROM agent_sandboxes g
                    WHERE ($3 = 'all' OR g.state = $3)
                      AND ($4 OR g.archived_at IS NULL)
                      AND ($1::text IS NULL OR g.id > $1)
                    ORDER BY g.id LIMIT $2
                )
                SELECT {ADMIN_SANDBOX_COLUMNS_SQL},
                       incident.last_incident, incident.last_incident_at
                FROM page g
                {ADMIN_SANDBOX_JOINS_SQL}
                LEFT JOIN LATERAL (
                    SELECT substr(e.event_type, 10) AS last_incident, e.created_at AS last_incident_at
                    FROM agent_sandbox_events e
                    WHERE e.sandbox_id = g.id AND starts_with(e.event_type, 'incident.')
                      AND e.created_at > NOW() - INTERVAL '24 hours'
                    ORDER BY e.id DESC
                    LIMIT 1
                ) incident ON TRUE
                ORDER BY g.id
                """,
                cursor.after_id if cursor else None,
                limit + 1,
                state,
                include_archived,
            )
        sandboxes = [inventory_view(row, observed_at) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            next_cursor = encode_cursor(
                SandboxCursor(
                    scope=sandbox_cursor_scope(state, include_archived), after_id=sandboxes[-1].id
                )
            )
        return AdminSandboxList(
            sandboxes=sandboxes,
            total_count=total_count,
            observed_at=observed_at,
            next_cursor=next_cursor,
        )

    @override
    async def detail(self, sandbox_id: str) -> AdminSandboxDetail | None:
        # Inspect one group and its current bounded membership in a single snapshot.
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            observed_at = await conn.fetchval("SELECT NOW()")
            row = await conn.fetchrow(
                f"""
                SELECT {ADMIN_SANDBOX_COLUMNS_SQL}
                FROM agent_sandboxes g
                {ADMIN_SANDBOX_JOINS_SQL}
                WHERE g.id = $1
                """,
                sandbox_id,
            )
            if row is None:
                return None
            member_rows = await conn.fetch(
                """
                SELECT m.thread_id, LEFT(m.user_id, 256) AS user_id,
                       CASE WHEN t.title_source IN ('generated', 'manual')
                            THEN LEFT(t.title, 160) END AS title,
                       m.resident_slot_id, m.resident_state, m.context_status, m.native_state,
                       m.active_attempt_id, m.last_settled_job_id, m.created_at, m.updated_at
                FROM agent_thread_sandbox_memberships m
                JOIN agent_threads t ON t.id = m.thread_id AND t.user_id = m.user_id
                WHERE m.sandbox_id = $1 AND m.resident_slot_id IS NOT NULL
                ORDER BY m.resident_slot_id, m.thread_id LIMIT 128
                """,
                sandbox_id,
            )
            deletion_attempt_rows = await conn.fetch(
                """
                SELECT correlation_id, request_id, host_id, attempt_number, stage, outcome,
                       failure_code, sandbox_manager_status, retry_class, retry_scheduled,
                       cleanup_outcome, started_at, updated_at, finished_at
                FROM agent_sandbox_deletion_attempts
                WHERE sandbox_id=$1
                ORDER BY started_at DESC, attempt_number DESC
                LIMIT 50
                """,
                sandbox_id,
            )
            latest_checkpoint = await _latest_checkpoint(conn, sandbox_id)
        return AdminSandboxDetail(
            sandbox=inventory_view(row, observed_at),
            members=[AdminSandboxMember.model_validate(dict(member)) for member in member_rows],
            observed_at=observed_at,
            latest_checkpoint=latest_checkpoint,
            deletion_attempts=[
                AdminSandboxDeletionAttempt.model_validate(
                    {**dict(attempt), "correlation_id": str(attempt["correlation_id"])}
                )
                for attempt in deletion_attempt_rows
            ],
        )

    @override
    async def trajectory(
        self,
        sandbox_id: str,
        *,
        cursor: SandboxTrajectoryCursor | None,
        limit: int,
    ) -> AdminSandboxTrajectoryPage | None:
        # Page events and return an origin-first, bounded membership summary.
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            observed_at = await conn.fetchval("SELECT NOW()")
            row = await conn.fetchrow(
                f"""
                SELECT {ADMIN_SANDBOX_COLUMNS_SQL},
                       members.member_history_count
                FROM agent_sandboxes g
                {ADMIN_SANDBOX_JOINS_SQL}
                WHERE g.id = $1
                """,
                sandbox_id,
            )
            if row is None:
                return None
            member_rows = await conn.fetch(
                """
                SELECT m.thread_id, LEFT(m.user_id, 256) AS user_id,
                       CASE WHEN t.title_source IN ('generated', 'manual')
                            THEN LEFT(t.title, 160) END AS title,
                       m.resident_slot_id, m.resident_state, m.context_status, m.native_state,
                       m.active_attempt_id, m.last_settled_job_id, m.created_at, m.updated_at
                FROM agent_thread_sandbox_memberships m
                JOIN agent_threads t ON t.id = m.thread_id AND t.user_id = m.user_id
                WHERE m.sandbox_id = $1
                ORDER BY (m.thread_id = $2) DESC, m.created_at, m.thread_id
                LIMIT $3
                """,
                sandbox_id,
                row["origin_thread_id"],
                SANDBOX_TRAJECTORY_MEMBER_LIMIT,
            )
            snapshot_id = (
                cursor.snapshot_id
                if cursor is not None
                else await conn.fetchval(
                    "SELECT COALESCE(MAX(id), 0) FROM agent_sandbox_events WHERE sandbox_id = $1",
                    sandbox_id,
                )
            )
            event_rows = await conn.fetch(
                """
                SELECT id, generation, event_type, from_state, to_state,
                       source, actor_id, details, created_at
                FROM agent_sandbox_events
                WHERE sandbox_id = $1 AND id <= $2
                  AND ($3::bigint IS NULL OR id < $3)
                ORDER BY id DESC
                LIMIT $4
                """,
                sandbox_id,
                snapshot_id,
                cursor.before_id if cursor else None,
                limit + 1,
            )
            latest_checkpoint = await _latest_checkpoint(conn, sandbox_id)
        member_history_count = int(row["member_history_count"])
        events = []
        for event_row in event_rows[:limit]:
            event = dict(event_row)
            event["details"] = load_json(event["details"]) or {}
            events.append(AdminSandboxTrajectoryEvent.model_validate(event))
        next_cursor = None
        if len(event_rows) > limit:
            next_cursor = encode_cursor(
                SandboxTrajectoryCursor(
                    scope=sandbox_trajectory_cursor_scope(sandbox_id),
                    snapshot_id=snapshot_id,
                    before_id=events[-1].id,
                )
            )
        return AdminSandboxTrajectoryPage(
            sandbox=inventory_view(row, observed_at),
            members=[AdminSandboxMember.model_validate(dict(member)) for member in member_rows],
            member_history_count=member_history_count,
            member_history_truncated=member_history_count > len(member_rows),
            events=events,
            observed_at=observed_at,
            next_cursor=next_cursor,
            latest_checkpoint=latest_checkpoint,
        )


async def _latest_checkpoint(
    conn: asyncpg.Connection, sandbox_id: str
) -> AdminSandboxCheckpoint | None:
    """Return the newest checkpoint a host reported for the sandbox, if any."""
    row = await conn.fetchrow(
        """
        SELECT id, generation, host, size_bytes, new_layer_bytes, state,
               captured_at, recorded_at, durations_ms
        FROM agent_sandbox_checkpoints
        WHERE sandbox_id = $1
        ORDER BY captured_at DESC, recorded_at DESC
        LIMIT 1
        """,
        sandbox_id,
    )
    if row is None:
        return None
    checkpoint = dict(row)
    checkpoint["durations_ms"] = load_json(checkpoint["durations_ms"]) or {}
    return AdminSandboxCheckpoint.model_validate(checkpoint)

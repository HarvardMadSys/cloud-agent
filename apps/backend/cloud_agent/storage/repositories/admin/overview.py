"""The admin Overview's counts: applications waiting, turns that failed, and shared-token use.

Each selects rows exactly as the list its number links to does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.domain.admin_tokens import SHARED_ADMIN_TOKEN_ACTOR
from cloud_agent.ports.admin_queries import AdminOverviewQueries

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg


class PostgresAdminOverviewQueries(AdminOverviewQueries):
    """Read-only counts for the admin Overview."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the Agent database's existing connection pool."""
        self._pool = pool

    @override
    async def pending_applications(self) -> tuple[int, datetime | None]:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT count(*) AS waiting, min(submitted_at) AS oldest "
                "FROM agent_local_admissions WHERE status = 'pending'"
            )
        return int(row["waiting"]), row["oldest"]

    @override
    async def failed_turns(self, *, since: datetime, until: datetime) -> int:
        async with self._pool.acquire() as conn:
            count = await conn.fetchval(
                "SELECT count(*) FROM agent_jobs "
                "WHERE state = 'failed' AND created_at >= $1 AND created_at < $2 "
                "AND fork_source_job_id IS NULL",
                since,
                until,
            )
        return int(count)

    @override
    async def shared_token_actions(self, *, since: datetime) -> tuple[int, datetime | None]:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT count(*) AS actions, max(created_at) AS latest "
                "FROM agent_admin_audit_log "
                "WHERE actor_type = 'break_glass' AND actor_id = $1 AND created_at >= $2",
                SHARED_ADMIN_TOKEN_ACTOR,
                since,
            )
        return int(row["actions"]), row["latest"]

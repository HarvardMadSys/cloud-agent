"""The admin Overview's counts: applications, turns, and what the shared token was used for.

Each count of a list selects rows exactly as the list its number links to does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.domain.admin_tokens import SHARED_ADMIN_TOKEN_ACTOR
from cloud_agent.domain.sandbox_group import DeletionState, sql_list
from cloud_agent.ports.admin_queries import (
    AdminOverviewQueries,
    FailedTurns,
    HostTurns,
    PendingApplications,
    SandboxDeletion,
    UnfinishedDeletions,
    UnfinishedTurns,
)
from cloud_agent.storage._sql.jobs import first_unfinished_turn
from cloud_agent.storage._sql.local_accounts import ACCOUNT_COLUMNS, ACCOUNT_FROM, record
from cloud_agent.storage._sql.server_names import server_name_sql

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg


class PostgresAdminOverviewQueries(AdminOverviewQueries):
    """Read-only counts for the admin Overview."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the Agent database's existing connection pool."""
        self._pool = pool

    @override
    async def pending_applications(self, *, named: int) -> PendingApplications:
        # One snapshot, so that the names are of the people counted.
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            row = await conn.fetchrow(
                "SELECT count(*) AS waiting, min(submitted_at) AS oldest "
                "FROM agent_local_admissions WHERE status = 'pending'"
            )
            first = await conn.fetch(
                f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} WHERE m.status = 'pending' "
                "ORDER BY m.submitted_at, a.id LIMIT $1",
                named,
            )
        accounts = [record(account) for account in first]
        return PendingApplications(
            count=int(row["waiting"]),
            oldest_submitted_at=row["oldest"],
            names=[account.user_name or account.label for account in accounts],
        )

    @override
    async def unfinished_turns(self) -> UnfinishedTurns:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT count(*) FILTER (WHERE j.state = 'running') AS running,
                       count(*) FILTER (
                           WHERE j.state = 'queued' AND NOT j.cancel_requested
                             AND {first_unfinished_turn("j")}
                       ) AS waiting
                FROM agent_jobs j WHERE j.state IN ('queued', 'running')
                """
            )
        return UnfinishedTurns(running=int(row["running"]), waiting=int(row["waiting"]))

    @override
    async def unfinished_deletions(self, *, before: datetime, named: int) -> UnfinishedDeletions:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT id, deletion_requested_at, count(*) OVER () AS deletions
                FROM agent_sandboxes
                WHERE deletion_state IN {sql_list(DeletionState.PENDING, DeletionState.ARCHIVED)}
                  AND deletion_requested_at < $1
                ORDER BY deletion_requested_at, id LIMIT $2
                """,
                before,
                named,
            )
        return UnfinishedDeletions(
            count=int(rows[0]["deletions"]) if rows else 0,
            oldest=[SandboxDeletion(row["id"], row["deletion_requested_at"]) for row in rows],
        )

    @override
    async def failed_turns(self, *, since: datetime, until: datetime) -> FailedTurns:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT last.host_id AS host, {server_name_sql("h", "last.host_id")} AS name,
                       count(*) AS turns
                FROM agent_jobs j
                LEFT JOIN LATERAL (
                    SELECT a.host_id FROM agent_attempts a
                    WHERE a.job_id = j.id ORDER BY a.attempt_no DESC LIMIT 1
                ) last ON TRUE
                LEFT JOIN agent_runner_hosts h ON h.host = last.host_id
                WHERE j.state = 'failed' AND j.created_at >= $1 AND j.created_at < $2
                  AND j.fork_source_job_id IS NULL
                GROUP BY 1, 2 ORDER BY turns DESC, host
                """,
                since,
                until,
            )
        most = next((row for row in rows if row["host"] is not None), None)
        return FailedTurns(
            count=sum(int(row["turns"]) for row in rows),
            most_on=HostTurns(host=most["host"], name=most["name"], count=int(most["turns"]))
            if most
            else None,
        )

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

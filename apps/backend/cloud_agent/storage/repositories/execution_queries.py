"""Postgres implementation of the Execution reads port."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.ports.execution_queries import ExecutionQueries
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.sandbox import THREAD_SANDBOX_SOURCE
from cloud_agent.storage._sql.turn_tries import read_tries

if TYPE_CHECKING:
    from typing import Any

    import asyncpg

    from cloud_agent.domain.turn_endings import Tries


class PostgresExecutionQueries(ExecutionQueries):
    """Reading a job's attempts."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def newest_attempt(self, *, job_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id AS attempt_id, continuity_mode, context_status, started_at, finished_at
                FROM agent_attempts
                WHERE job_id = $1
                ORDER BY attempt_no DESC
                LIMIT 1
                """,
                job_id,
            )
        return None if row is None else dict(row)

    @override
    async def get_attempt(self, *, job_id: str, attempt_id: int) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT a.id AS attempt_id, a.job_id, a.attempt_no, a.lease_generation,
                       a.host_id, a.status, a.started_at, a.finished_at,
                       to_jsonb(s) AS thread_sandbox
                FROM agent_attempts a
                LEFT JOIN {THREAD_SANDBOX_SOURCE} ON s.thread_id = a.thread_id
                WHERE a.id = $1 AND a.job_id = $2
                """,
                attempt_id,
                job_id,
            )
        if row is None:
            return None
        attempt = dict(row)
        attempt["thread_sandbox"] = load_json(attempt.get("thread_sandbox"))
        return attempt

    @override
    async def tries_so_far(self, *, attempt_id: int, lease_generation: int) -> Tries | None:
        async with self._pool.acquire() as conn:
            leased = leased_attempt_sql("$1", "$2")
            return await read_tries(conn, leased, attempt_id, lease_generation)

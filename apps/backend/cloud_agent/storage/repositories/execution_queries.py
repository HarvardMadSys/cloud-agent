"""Reading attempts. Nothing here writes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.turn_tries import read_tries

if TYPE_CHECKING:
    from typing import Any

    import asyncpg

    from cloud_agent.domain.turn_endings import Tries


class PostgresExecutionQueries:
    """Reading a job's attempts."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def newest_attempt(self, *, job_id: str) -> dict[str, Any] | None:
        """The job's newest attempt: when it ran and the context it ran in. None before the first."""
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

    async def tries_so_far(self, *, attempt_id: int, lease_generation: int) -> Tries | None:
        """What came before a running attempt that could not start its turn.

        ``None`` when the attempt's lease is over.
        """
        async with self._pool.acquire() as conn:
            leased = leased_attempt_sql("$1", "$2")
            return await read_tries(conn, leased, attempt_id, lease_generation)

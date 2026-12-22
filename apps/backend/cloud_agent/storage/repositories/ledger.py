"""Postgres implementation of the job usage port: a job's usage, from its attempts' rollups."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.ledger import LedgerRepository
from cloud_agent.storage._sql.attempt_rollups import read_job_rollups, store_attempt_rollups
from cloud_agent.storage._sql.ledger import fetch_snapshot_version

if TYPE_CHECKING:
    from typing import Any

    import asyncpg

logger = get_logger(__name__)


class PostgresLedgerRepository(LedgerRepository):
    """A job's reported usage, read from one snapshot."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def job_usage_reads(self, *, job_id: str, user_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                job = await conn.fetchrow(
                    """
                    SELECT j.id, j.user_id, j.state, j.runtime, j.model_connection_id
                    FROM agent_jobs j
                    LEFT JOIN agent_threads t ON t.id = j.thread_id
                    WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
                    """,
                    job_id,
                    user_id,
                )
                if job is None:
                    return None
                rollups, stale, refreshed = await read_job_rollups(conn, job_id)
                version = await fetch_snapshot_version(conn)
            if refreshed:
                try:
                    await store_attempt_rollups(conn, stale, refreshed)
                except Exception:
                    # Outside the snapshot the answer came from: a failure costs
                    # the next read the same reduction, never this read's answer.
                    logger.warning("agent_usage_rollup_store_failed", exc_info=True)
        return {"job": dict(job), "rollups": rollups, "version": version}

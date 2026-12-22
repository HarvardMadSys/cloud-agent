"""Postgres implementation of the Host capacity observations and their history port."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.ports.host_capacity import HostCapacityRepository
from cloud_agent.schemas.capacity_protocol import history_window

if TYPE_CHECKING:
    from typing import Any

    import asyncpg

    from cloud_agent.schemas.capacity_protocol import CapacityHistoryPointWrite


async def insert_capacity_history_point(
    conn: Any,
    *,
    host: str,
    capacity_epoch: Any,
    point: CapacityHistoryPointWrite,
) -> bool:
    """Keep one observation for a host, epoch and minute; whether it was inserted.

    On the caller's connection: the heartbeat that accepted the sample holds the host's row,
    and ``capacity_epoch`` is the one it wrote. The first observation of a minute stays, so
    replicas and retries cannot move it.
    """
    inserted = await conn.fetchval(
        """
        INSERT INTO agent_host_capacity_history (
            host, capacity_epoch, bucket_at, sampled_at, sample_id, linux_boot_id,
            cpu_percent, cpu_logical_count, cpu_window_seconds, cpu_missing_reason,
            memory_total_bytes, memory_available_bytes, memory_missing_reason
        )
        VALUES ($1, $2, $3, $4, $5::uuid, $6::uuid, $7, $8, $9, $10, $11, $12, $13)
        ON CONFLICT DO NOTHING
        RETURNING bucket_at
        """,
        host,
        capacity_epoch,
        point.bucket_at,
        point.sampled_at,
        point.sample_id,
        point.linux_boot_id,
        point.cpu_percent,
        point.cpu_logical_count,
        point.cpu_window_seconds,
        point.cpu_missing_reason,
        point.memory_total_bytes,
        point.memory_available_bytes,
        point.memory_missing_reason,
    )
    return inserted is not None


class PostgresHostCapacityRepository(HostCapacityRepository):
    """Host capacity: what each machine is actually doing."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def prune_capacity_history(self, *, older_than_seconds: float, limit: int = 2000) -> int:
        async with self._pool.acquire() as conn:
            # Counted in the outer SELECT: ``fetchval`` of a RETURNING answers its first row.
            removed = await conn.fetchval(
                """
                WITH expired AS (
                    SELECT ctid FROM agent_host_capacity_history
                    WHERE bucket_at < NOW() - make_interval(secs => $1::double precision)
                    LIMIT $2
                ), removed AS (
                    DELETE FROM agent_host_capacity_history h
                    USING expired
                    WHERE h.ctid = expired.ctid
                    RETURNING 1
                )
                SELECT count(*) FROM removed
                """,
                older_than_seconds,
                limit,
            )
        return 0 if removed is None else int(removed)

    @override
    async def host_capacity_history(
        self, *, host: str, range_seconds: int
    ) -> dict[str, Any] | None:
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            observed_at = await conn.fetchval("SELECT NOW()")
            epoch = await conn.fetchval(
                "SELECT capacity_epoch FROM agent_runner_hosts WHERE host = $1", host
            )
            if epoch is None:
                return None
            since, until = history_window(now=observed_at, seconds=range_seconds)
            rows = await conn.fetch(
                """
                SELECT bucket_at, sampled_at, linux_boot_id, cpu_percent,
                       cpu_logical_count, cpu_window_seconds, cpu_missing_reason,
                       memory_total_bytes, memory_available_bytes, memory_missing_reason
                FROM agent_host_capacity_history
                WHERE host = $1 AND capacity_epoch = $2
                  AND bucket_at >= $3 AND bucket_at <= $4
                ORDER BY bucket_at
                """,
                host,
                epoch,
                since,
                until,
            )
        return {
            "capacity_epoch": epoch,
            "since": since,
            "until": until,
            "observed_at": observed_at,
            "rows": [dict(row) for row in rows],
        }

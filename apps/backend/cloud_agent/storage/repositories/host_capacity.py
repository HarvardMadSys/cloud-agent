"""What each machine is actually doing: its observed CPU and memory, and their history.

Separate from the host pool. A host can hold scheduling quota and still be unusable, and the two
have opposite remedies: the admin chart reads this, the scheduler reads the pool.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.schemas.capacity_protocol import first_history_point, history_window

if TYPE_CHECKING:
    from datetime import datetime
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


class PostgresHostCapacityRepository:
    """Host capacity: what each machine is actually doing.

    Reading and retention only. The heartbeat that accepts an observation writes its history point
    in its own transaction, with :func:`insert_capacity_history_point`: a sample that is only in the
    host's row is overwritten by the next heartbeat, and a reader on its own clock would miss it.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def prune_capacity_history(self, *, older_than_seconds: float, limit: int = 2000) -> int:
        """Delete one bounded batch of history older than the retention window.

        Bounded because this runs beside the reaper and the maintenance loops on the
        same database: an unbounded ``DELETE`` after a control-plane outage
        would hold locks for as long as it took to remove the backlog, and the
        work it delayed is recovering jobs.

        Args:
            older_than_seconds: Retention window.
            limit: Rows this call may remove.

        Returns:
            How many rows were removed.
        """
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

    async def host_capacity_history(
        self, *, host: str, range_seconds: int, points_since: datetime | None = None
    ) -> dict[str, Any] | None:
        """Read one host's stored capacity history for the current epoch.

        The epoch and the points come from a single read-only repeatable-read
        view, which is what stops a re-enrollment landing between them from
        returning a window labelled with one generation and filled from
        another.

        Args:
            host: Enrollment name.
            range_seconds: Window length ending at the read's own minute.
            points_since: Leave out the rows before this minute. The window
                stays the whole range.

        Returns:
            ``{"capacity_epoch", "since", "until", "points_from",
            "observed_at", "rows"}``, or ``None`` when no such host exists.
            ``points_from`` is the first minute the rows cover. A host that
            has never reported capacity answers with an empty point list
            rather than ``None``: it exists, and "not measured" is a different
            answer from "not here".
        """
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
            points_from = first_history_point(points_since=points_since, since=since, until=until)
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
                points_from,
                until,
            )
        return {
            "capacity_epoch": epoch,
            "since": since,
            "until": until,
            "points_from": points_from,
            "observed_at": observed_at,
            "rows": [dict(row) for row in rows],
        }

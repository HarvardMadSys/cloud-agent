"""The one read behind the metrics endpoint's queue, turn and Host values."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.host_pool import HOST_DRAINING, HOST_ONLINE
from cloud_agent.domain.metrics import DeploymentReading, HostSlots, PoolUsage, TurnProgress
from cloud_agent.storage._sql.environment_runs import env_runs_holding_slots
from cloud_agent.storage._sql.jobs import runnable_queued_turn

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    import asyncpg


def _waiting_since(job: str, *, own_attempts: bool) -> str:
    """SQL: when turn ``job`` began to wait for a Host.

    When it was sent, or, if later, when the conversation's last attempt
    before it ended: a follow-up sent while an earlier turn runs waits for
    that turn, not for a Host. With ``own_attempts``, a turn that is queued
    again waits from the end of its own last attempt.
    """
    turns = "<=" if own_attempts else "<"
    return f"""GREATEST({job}.created_at, (
        SELECT MAX(before.finished_at)
        FROM agent_attempts before
        JOIN agent_jobs earlier ON earlier.id = before.job_id
        WHERE before.thread_id = {job}.thread_id AND earlier.turn_no {turns} {job}.turn_no
    ))"""


#: The turns that wait for a Host: the one WHERE clause that decides both the
#: count and the age. A rule that keeps a turn queued on purpose, whatever the
#: Hosts have free, must leave it out here, or the queue alert fires for it.
_QUEUE_SQL = f"""
    SELECT COUNT(*) AS queued,
           COALESCE(EXTRACT(EPOCH FROM NOW() - MIN(since)), 0)::float8 AS oldest_wait_s
    FROM (
        SELECT {_waiting_since("j", own_attempts=True)} AS since
        FROM agent_jobs j
        WHERE {runnable_queued_turn("j", including_backoff=True)}
    ) waiting
"""

#: Every unfinished turn, the turns the caller still follows, and the turns
#: created since its last read, which may have ended already. A Fork's copies
#: of finished turns never ran, so they are left out. An hour bounds the read
#: after a long time without a scrape.
_TURNS_SQL = f"""
    WITH followed AS (
        SELECT id FROM agent_jobs WHERE state IN ('queued', 'running')
        UNION
        SELECT id FROM agent_jobs
        WHERE created_at >= $1 AND created_at >= NOW() - INTERVAL '1 hour'
        UNION
        SELECT unnest($2::text[])
    )
    SELECT j.id, j.state,
           CASE WHEN first.started_at >= $1 THEN GREATEST(0, EXTRACT(EPOCH FROM
               first.started_at - {_waiting_since("j", own_attempts=False)}
           ))::float8 END AS start_wait_s
    FROM followed
    JOIN agent_jobs j ON j.id = followed.id
    LEFT JOIN agent_attempts first ON first.job_id = j.id AND first.attempt_no = 1
    WHERE j.fork_source_job_id IS NULL
"""

#: The slots a claim counts: its ceiling is the lower of what the Host reports
#: and what an administrator asked for, and environment runs hold slots too.
#: A Host that is offline has none to offer, so it is left out.
_HOSTS_SQL = f"""
    SELECT h.host, LEAST(h.slots_total, h.slots_desired) AS slots,
           h.slots_used + {env_runs_holding_slots("h.host")} AS used
    FROM agent_runner_hosts h
    WHERE h.status IN ('{HOST_ONLINE}', '{HOST_DRAINING}')
    ORDER BY h.host
"""


class PostgresMetricsQueries:
    """Read what the metrics endpoint exposes, without taking any lock."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Read through the caller's pool, whose own usage is reported too."""
        self._pool = pool

    def pool_usage(self) -> PoolUsage:
        """How much of the pool is taken now. Asks the database nothing."""
        return PoolUsage(
            in_use=self._pool.get_size() - self._pool.get_idle_size(),
            size=self._pool.get_max_size(),
        )

    async def read_deployment(
        self, *, since: datetime | None, followed: Collection[str]
    ) -> DeploymentReading:
        """Read them all in one repeatable-read transaction."""
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            read_at = await conn.fetchval("SELECT NOW()")
            queue = await conn.fetchrow(_QUEUE_SQL)
            turns = await conn.fetch(_TURNS_SQL, since, list(followed))
            hosts = await conn.fetch(_HOSTS_SQL)
        return DeploymentReading(
            read_at=read_at,
            queued=queue["queued"],
            oldest_wait_s=max(0.0, queue["oldest_wait_s"]),
            hosts=tuple(
                HostSlots(host=row["host"], slots=row["slots"], used=row["used"]) for row in hosts
            ),
            turns=tuple(
                TurnProgress(
                    turn_id=row["id"], state=row["state"], start_wait_s=row["start_wait_s"]
                )
                for row in turns
            ),
        )

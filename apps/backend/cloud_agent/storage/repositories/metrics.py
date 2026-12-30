"""The reads behind the private metrics endpoint's queue, turn and Host values.

What counts in a background queue is defined beside that queue's claim.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.host_pool import HOST_DISABLED, HOST_DRAINING, HOST_ONLINE
from cloud_agent.domain.metrics import (
    BackgroundQueue,
    DeploymentReading,
    HostSlots,
    HostSuccesses,
    PoolUsage,
    QueueFigures,
    TurnProgress,
)
from cloud_agent.storage._sql.environment_claims import ENVIRONMENT_RUN_FIGURES_SQL
from cloud_agent.storage._sql.fork_queue import FORK_FIGURES_SQL
from cloud_agent.storage._sql.host_slots import slots_beside_turns
from cloud_agent.storage._sql.hosts import HOST_REMOVED_SQL
from cloud_agent.storage._sql.jobs import runnable_queued_turn
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.sandbox_transitions import DELETION_FIGURES_SQL
from cloud_agent.storage._sql.turn_caps import effective_running_cap, last_at_running_cap
from cloud_agent.storage.repositories.account_broadcasts import BROADCAST_FIGURES_SQL
from cloud_agent.storage.repositories.compute.operations import OPERATION_FIGURES_SQL
from cloud_agent.storage.repositories.environment_snapshots import SNAPSHOT_DELETION_FIGURES_SQL
from cloud_agent.storage.repositories.goal_wakeups import WAKEUP_FIGURES_SQL
from cloud_agent.storage.repositories.pending_messages import SEND_NOW_FIGURES_SQL
from cloud_agent_shared.host_loops import HOST_LOOPS

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    import asyncpg


def _waiting_since(*, own_attempts: bool) -> str:
    """SQL: when turn ``j`` began to wait for a Host.

    When it was sent, or, if later, when the conversation's last attempt before it ended. With
    ``own_attempts``, a turn that is queued again waits from the end of its own last attempt.
    """
    turns = "<=" if own_attempts else "<"
    return f"""GREATEST(j.created_at, (
        SELECT MAX(before.finished_at)
        FROM agent_attempts before
        JOIN agent_jobs earlier ON earlier.id = before.job_id
        WHERE before.thread_id = j.thread_id AND earlier.turn_no {turns} j.turn_no
    ))"""


#: Queued turn ``j`` that a Host still in the pool may run. One that only a removed Host could run
#: has an alarm of its own (``queued_for_removed_host``).
_WAITS_FOR_HOST_SQL = f"""{runnable_queued_turn("j", including_backoff=True)}
          AND NOT EXISTS (
              SELECT 1 FROM agent_thread_sandbox_memberships m
              JOIN agent_sandboxes g ON g.id = m.sandbox_id
              WHERE m.thread_id = j.thread_id AND {HOST_REMOVED_SQL}
          )"""

#: The turns that wait for a Host, their count and age. A rule that keeps a turn queued on
#: purpose, whatever the Hosts have free, must leave it out here, or the queue alert fires.
_QUEUE_SQL = f"""
    SELECT COUNT(*) AS queued,
           COALESCE(EXTRACT(EPOCH FROM NOW() - MIN(since)), 0)::float8 AS oldest_wait_s
    FROM (
        SELECT {_waiting_since(own_attempts=True)} AS since
        FROM agent_jobs j
        WHERE {_WAITS_FOR_HOST_SQL}
    ) waiting
"""

#: The same while running turns are capped, by the deployment (``$1``, ``0`` for no limit) or for
#: one account. An owner's queued turns count only up to the places their cap leaves them, which
#: go to the oldest turns, those in claim backoff last, as claims give them out. A turn waits for
#: a Host only from when its owner was last at the cap.
_QUEUE_UNDER_CAP_SQL = f"""
    WITH queued AS (
        SELECT j.user_id, j.thread_id, j.turn_no, j.created_at,
               ROW_NUMBER() OVER (
                   PARTITION BY j.user_id
                   ORDER BY COALESCE(j.claim_retry_at > clock_timestamp(), FALSE),
                            j.created_at, j.id
               ) AS place
        FROM agent_jobs j
        WHERE {_WAITS_FOR_HOST_SQL}
    ), owners AS (
        SELECT o.user_id, {effective_running_cap("o.user_id", "$1")} AS cap, (
                   SELECT COUNT(*) FROM agent_jobs r
                   WHERE r.user_id = o.user_id AND r.state = 'running'
               ) AS running
        FROM (SELECT DISTINCT user_id FROM queued) o
    ), first_waiting AS (
        SELECT j.user_id, o.cap, COUNT(*) AS turns,
               MIN({_waiting_since(own_attempts=True)}) AS since
        FROM queued j
        JOIN owners o ON o.user_id = j.user_id
        WHERE o.cap IS NULL OR j.place <= o.cap - o.running
        GROUP BY j.user_id, o.cap
    )
    SELECT COALESCE(SUM(f.turns), 0)::bigint AS queued,
           COALESCE(EXTRACT(EPOCH FROM NOW() - MIN(GREATEST(f.since, CASE
               WHEN f.cap IS NOT NULL
               THEN {last_at_running_cap("f.user_id", "$1", since="f.since", until="NOW()")}
           END))), 0)::float8 AS oldest_wait_s
    FROM first_waiting f
"""


#: Every unfinished turn, the turns the caller still follows, and those created since its last
#: read, at most an hour back. A Fork's copies of finished turns never ran, so they are left out.
def _turns_sql(began_to_wait: str) -> str:
    return f"""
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
               first.started_at - {began_to_wait}
           ))::float8 END AS start_wait_s,
           (SELECT last.host_id FROM agent_attempts last
            WHERE last.job_id = j.id
            ORDER BY last.attempt_no DESC LIMIT 1) AS host
    FROM followed
    JOIN agent_jobs j ON j.id = followed.id
    LEFT JOIN agent_attempts first ON first.job_id = j.id AND first.attempt_no = 1
    WHERE j.fork_source_job_id IS NULL
"""


_TURNS_SQL = _turns_sql(_waiting_since(own_attempts=False))

#: The same while running turns are capped, by the deployment (``$3``) or for
#: one account: a turn did not wait for a Host before its owner left the cap.
_TURNS_UNDER_CAP_SQL = _turns_sql(
    f"""GREATEST({_waiting_since(own_attempts=False)},
        {last_at_running_cap("j.user_id", "$3", since="j.created_at", until="first.started_at")})"""
)

#: The slots a claim counts: its ceiling is the lower of what the Host reports
#: and what an administrator asked for, and environment runs and sign-ins hold slots too.
#: A Host that is offline has none to offer, so it is left out.
_HOSTS_SQL = f"""
    SELECT h.host, LEAST(h.slots_total, h.slots_desired) AS slots,
           h.slots_used + {slots_beside_turns("h.host")} AS used
    FROM agent_runner_hosts h
    WHERE h.status IN ('{HOST_ONLINE}', '{HOST_DRAINING}')
    ORDER BY h.host
"""

#: One row for each background queue. ``$1`` is the limit on queued turns per user, 0 for none.
BACKGROUND_QUEUES_SQL = "\nUNION ALL".join(
    (
        OPERATION_FIGURES_SQL,
        DELETION_FIGURES_SQL,
        WAKEUP_FIGURES_SQL,
        BROADCAST_FIGURES_SQL,
        ENVIRONMENT_RUN_FIGURES_SQL,
        SNAPSHOT_DELETION_FIGURES_SQL,
        FORK_FIGURES_SQL,
        SEND_NOW_FIGURES_SQL,
    )
)

#: A Host that is offline or died while it drained is what the times are for.
_HOST_SUCCESSES_SQL = f"""
    SELECT host, host_loops, EXTRACT(EPOCH FROM last_heartbeat_at)::float8 AS heartbeat_at
    FROM agent_runner_hosts
    WHERE last_heartbeat_at IS NOT NULL AND status <> '{HOST_DISABLED}'
    ORDER BY host
"""


def _successes(row: asyncpg.Record) -> HostSuccesses:
    # A loop that a later release dropped may still have its last time in the row.
    kept = load_json(row["host_loops"]) or {}
    return HostSuccesses(
        host=row["host"],
        heartbeat_at=row["heartbeat_at"],
        loops={name: kept[name] for name in HOST_LOOPS if name in kept},
    )


class PostgresMetricsQueries:
    """Read what the metrics endpoint exposes, without taking any lock."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Read through the caller's pool, whose own usage is reported too."""
        self._pool = pool

    def pool_usage(self) -> PoolUsage:
        """How much of the connection pool is taken now. Asks the database nothing."""
        return PoolUsage(
            in_use=self._pool.get_size() - self._pool.get_idle_size(),
            size=self._pool.get_max_size(),
        )

    async def read_deployment(
        self,
        *,
        since: datetime | None,
        followed: Collection[str],
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> DeploymentReading:
        """The queue, the Hosts and the turns' progress, from one snapshot.

        Args:
            since: From when created turns and first attempts are reported;
                ``None`` reports unfinished turns alone, with no waits.
            followed: Turns to report whatever became of them. One that no
                longer exists is left out.
            max_running_turns_per_user: The deployment's cap on running turns,
                ``0`` for no limit, from ``turns.max_running_per_user``. A turn
                its owner's cap holds back does not wait for a Host: it is not
                in the queue's count or age, and no wait begins before its
                owner was last at the cap.
            running_turn_exceptions: Whether an account may have a cap of its
                own, which replaces the deployment's.
        """
        queue_sql, turns_sql = _QUEUE_SQL, _TURNS_SQL
        cap: tuple[int, ...] = ()
        if max_running_turns_per_user or running_turn_exceptions:
            queue_sql, turns_sql = _QUEUE_UNDER_CAP_SQL, _TURNS_UNDER_CAP_SQL
            cap = (max_running_turns_per_user,)
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            read_at = await conn.fetchval("SELECT NOW()")
            queue = await conn.fetchrow(queue_sql, *cap)
            turns = await conn.fetch(turns_sql, since, list(followed), *cap)
            hosts = await conn.fetch(_HOSTS_SQL)
            successes = await conn.fetch(_HOST_SUCCESSES_SQL)
        return DeploymentReading(
            read_at=read_at,
            queued=queue["queued"],
            oldest_wait_s=max(0.0, queue["oldest_wait_s"]),
            hosts=tuple(
                HostSlots(host=row["host"], slots=row["slots"], used=row["used"]) for row in hosts
            ),
            turns=tuple(
                TurnProgress(
                    turn_id=row["id"],
                    state=row["state"],
                    start_wait_s=row["start_wait_s"],
                    host=row["host"],
                )
                for row in turns
            ),
            successes=tuple(_successes(row) for row in successes),
        )

    async def read_background_queues(
        self, *, max_queued_turns_per_user: int = 0
    ) -> tuple[QueueFigures, ...]:
        """One for each :class:`~cloud_agent.domain.metrics.BackgroundQueue`, an empty one too.

        Args:
            max_queued_turns_per_user: The most turns one user may have queued,
                ``0`` for no limit, from ``turns.max_queued_per_user``. A goal's
                wakeup that this limit holds back waits and is not due.
        """
        rows = await self._pool.fetch(BACKGROUND_QUEUES_SQL, max_queued_turns_per_user)
        return tuple(
            QueueFigures(
                queue=BackgroundQueue(row["queue"]),
                waiting=row["waiting"],
                oldest_due_age_s=max(0.0, row["oldest_due_age_s"]),
                given_up=row["given_up"],
            )
            for row in rows
        )

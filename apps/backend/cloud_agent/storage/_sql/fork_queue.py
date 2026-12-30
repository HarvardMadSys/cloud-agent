"""Which Forks wait for a request or for the reaper, and the figures of that queue."""

from __future__ import annotations

from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.storage._sql.queue_figures import queue_figures_sql

#: How long a Fork may go without a request, or stay given up, before it is failed.
STALL_S = 900.0

#: Of a preparing Fork: the reaper fails it. A given-up one is due at a time that nothing moves.
#: Its lease then covers only a request to end it, which may arrive after the Fork has failed.
STALLED_PREPARING_SQL = """(end_due_at <= NOW()
    OR (end_due_at IS NULL AND updated_at < NOW() - make_interval(secs => {stall})
        AND (coordinator_lease_expires_at IS NULL
             OR coordinator_lease_expires_at <= clock_timestamp())))"""

#: Of a preparing Fork: no request holds it.
UNCOORDINATED_SQL = """(coordinator_token IS NULL
    OR coordinator_lease_expires_at IS NULL
    OR coordinator_lease_expires_at <= clock_timestamp())"""

#: A Fork whose request stopped waits for the next request, or, once its host has made it, for the
#: reaper to finalize it. Given up is one no request goes on with, until its host or the reaper
#: ends it: the owner forks again. It counts also while the request that gave it up holds its lease.
FORK_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.FORKS,
    f"""
    SELECT CASE WHEN state = 'preparing' THEN GREATEST(coordinator_lease_expires_at, updated_at)
                WHEN updated_at < NOW() - make_interval(secs => {STALL_S})
                THEN updated_at + make_interval(secs => {STALL_S})
           END AS due_since,
           end_due_at IS NOT NULL AND state = 'preparing' AS given_up
    FROM agent_session_forks
    WHERE state IN ('preparing', 'materialized')
      AND (state = 'materialized' OR end_due_at IS NOT NULL OR {UNCOORDINATED_SQL})
    """,
)

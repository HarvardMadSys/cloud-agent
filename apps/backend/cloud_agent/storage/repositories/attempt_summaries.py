"""Postgres implementation of the attempt summaries port.

A read of the Context view builds the profiles it finds missing. Built here first, soon after an
attempt ends, they do not make that read wait.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.context.context_profile import CONTEXT_PROFILE_VERSION
from cloud_agent.ports.attempt_summaries import AttemptSummaries, SummaryPass
from cloud_agent.storage.repositories.context_queries import refresh_profiles
from cloud_agent.storage.settling import AttemptSettler

if TYPE_CHECKING:
    import asyncpg

#: The window's ended attempts whose profile does not cover their newest event, or is another
#: reducer version's. Bounded by ids, so a pass costs the same on any history.
_UNSETTLED_SQL = """
    /* attempt_summaries_unsettled */
    WITH recent AS (
        SELECT a.id, a.job_id, a.status
        FROM agent_attempts a
        WHERE $1::bigint IS NULL OR a.id < $1
        ORDER BY a.id DESC
        LIMIT $2
    )
    SELECT bounds.oldest, bounds.attempts, stale.*
    FROM (SELECT MIN(id) AS oldest, COUNT(*) AS attempts FROM recent) bounds
    LEFT JOIN LATERAL (
        SELECT r.id AS attempt_id, r.job_id, latest.event_seq
        FROM recent r
        CROSS JOIN LATERAL (
            SELECT e.seq AS event_seq
            FROM agent_job_events e
            WHERE e.attempt_id = r.id
            ORDER BY e.seq DESC
            LIMIT 1
        ) latest
        LEFT JOIN agent_attempt_context_profiles p ON p.attempt_id = r.id
        WHERE r.status <> 'running'
          AND (p.attempt_id IS NULL OR p.event_seq <> latest.event_seq
               OR p.reducer_version <> $3)
    ) stale ON TRUE
    ORDER BY stale.attempt_id DESC
"""


class PostgresAttemptSummaryRepository(AttemptSummaries):
    """Builds the context profiles from the event ledger."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._settler = AttemptSettler(
            pool, lacking=_unsettled, build=_summarize, failure="agent_attempt_summary_failed"
        )

    @override
    async def settle(self, *, before: int | None, window: int, max_events: int) -> SummaryPass:
        return await self._settler.settle(before=before, window=window, max_events=max_events)


async def _unsettled(conn: Any, before: int | None, window: int) -> list[Any]:
    return list(await conn.fetch(_UNSETTLED_SQL, before, window, CONTEXT_PROFILE_VERSION))


async def _summarize(conn: Any, row: Any) -> None:
    target = {
        "attempt_id": int(row["attempt_id"]),
        "job_id": str(row["job_id"]),
        "event_seq": int(row["event_seq"]),
    }
    await refresh_profiles(conn, [target])

"""Postgres implementation of the attempt summaries port.

A read of the Usage page or the Context view builds the summaries it finds missing. Built here
first, soon after an attempt ends, they do not make that read wait.
"""

from __future__ import annotations

from typing import Any, ClassVar, override

import asyncpg

from cloud_agent.context.context_profile import CONTEXT_PROFILE_VERSION
from cloud_agent.domain.thread_stats import ATTEMPT_ROLLUP_VERSION
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.attempt_summaries import AttemptSummaries, SummaryPass
from cloud_agent.storage._sql.attempt_rollups import (
    refresh_attempt_rollups,
    store_attempt_rollups,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage.repositories.context_queries import refresh_profiles

logger = get_logger(__name__)

#: A database that does not answer, which says nothing about the attempt being summarized.
_NO_DATABASE = (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, OSError)

#: The window's ended attempts whose rollup or profile does not cover their newest event, or is
#: another reducer version's. Bounded by ids, so a pass costs the same on any history.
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
        SELECT r.id AS attempt_id, r.job_id, latest.event_seq,
               (s.attempt_id IS NULL OR s.event_seq <> latest.event_seq
                OR s.reducer_version <> $3) AS usage_stale,
               (p.attempt_id IS NULL OR p.event_seq <> latest.event_seq
                OR p.reducer_version <> $4) AS profile_stale
        FROM recent r
        CROSS JOIN LATERAL (
            SELECT e.seq AS event_seq
            FROM agent_job_events e
            WHERE e.attempt_id = r.id
            ORDER BY e.seq DESC
            LIMIT 1
        ) latest
        LEFT JOIN agent_attempt_thread_stats s ON s.attempt_id = r.id
        LEFT JOIN agent_attempt_context_profiles p ON p.attempt_id = r.id
        WHERE r.status <> 'running'
    ) stale ON stale.usage_stale OR stale.profile_stale
    ORDER BY stale.attempt_id DESC
"""

_STATE_SQL = "SELECT state FROM agent_attempt_thread_stats WHERE attempt_id = $1"


class AttemptSettler(AttemptSummaries):
    """Goes through a window of attempts and builds for each what it lacks.

    A subclass says which attempts lack something, and builds it.
    """

    #: Names what is built, in the log of a failure.
    _event: ClassVar[str]

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._pool = pool
        #: Attempts that failed or were cut short, and their newest event then: left alone
        #: until they have another, or one would hold up those behind it on every pass.
        self._given_up: dict[int, int] = {}

    async def _unsettled(self, conn: Any, before: int | None, window: int) -> list[Any]:
        """The window's ended attempts that lack something, newest first, each a row.

        Every row has the window's ``oldest`` attempt and its number of ``attempts``. There is one
        at least, whose ``attempt_id`` is null when nothing lacks. The others also have
        ``event_seq``, the attempt's newest event.
        """
        raise NotImplementedError

    async def _build(self, conn: Any, row: Any) -> None:
        """Build what the attempt of ``row`` lacks."""
        raise NotImplementedError

    @override
    async def settle(self, *, before: int | None, window: int, max_events: int) -> SummaryPass:
        async with self._pool.acquire() as conn:
            rows = await self._unsettled(conn, before, window)
        stale = [
            row
            for row in rows
            if row["attempt_id"] is not None
            and self._given_up.get(row["attempt_id"]) != row["event_seq"]
        ]
        events = done = 0
        for row in stale:
            if events >= max_events:
                break
            # A connection for each attempt: a backlog must not keep one from the requests.
            async with self._pool.acquire() as conn:
                # Before it starts, so that one the pass's deadline cancels is given up too.
                self._given_up[row["attempt_id"]] = row["event_seq"]
                try:
                    await self._build(conn, row)
                except _NO_DATABASE:
                    del self._given_up[row["attempt_id"]]
                    raise
                except Exception:
                    logger.warning(
                        self._event, exc_info=True, extra={"attempt_id": row["attempt_id"]}
                    )
                else:
                    del self._given_up[row["attempt_id"]]
            events += int(row["event_seq"])
            done += 1
        return SummaryPass(
            events=events,
            attempts=done,
            settled=done == len(stale),
            oldest=rows[0]["oldest"] if rows[0]["attempts"] == window else None,
        )


class PostgresAttemptSummaryRepository(AttemptSettler):
    """Builds the two per-attempt caches from the event ledger."""

    _event = "agent_attempt_summary_failed"

    @override
    async def _unsettled(self, conn: Any, before: int | None, window: int) -> list[Any]:
        return list(
            await conn.fetch(
                _UNSETTLED_SQL, before, window, ATTEMPT_ROLLUP_VERSION, CONTEXT_PROFILE_VERSION
            )
        )

    @override
    async def _build(self, conn: Any, row: Any) -> None:
        target = {
            "attempt_id": int(row["attempt_id"]),
            "job_id": str(row["job_id"]),
            "event_seq": int(row["event_seq"]),
        }
        if row["usage_stale"]:
            state = load_json(await conn.fetchval(_STATE_SQL, target["attempt_id"]))
            stale = [{**target, "resume": state}]
            await store_attempt_rollups(conn, stale, await refresh_attempt_rollups(conn, stale))
        if row["profile_stale"]:
            await refresh_profiles(conn, [target])

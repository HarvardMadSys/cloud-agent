"""Postgres implementation of the Execution reads port."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.domain.execution import JobStreamState
from cloud_agent.domain.thread_stats import summarize_thread_rollups
from cloud_agent.ports.execution_queries import ExecutionQueries
from cloud_agent.storage._sql.attempt_rollups import (
    STALE_STATE_SQL,
    partition_attempt_rollups,
    refresh_attempt_rollups,
    store_attempt_rollups,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.sandbox import THREAD_SANDBOX_SOURCE
from cloud_agent.storage._sql.thread_event_pages import THREAD_PAGE_SQL, ShownEvents

if TYPE_CHECKING:
    from typing import Any

    import asyncpg


#: A page of events ends with the event that takes its payloads past this many bytes. A page is
#: held until its reader has it; a thousand ordinary events take about 1.2 MB.
EVENT_PAGE_BYTES = 4 * 1024 * 1024
#: How many events such a page reads at a time. Each may be ``MAX_EVENT_PAYLOAD_BYTES``.
_EVENTS_PER_READ = 50
#: The same limit for a live stream's page, which a slow reader keeps for longer. An account may
#: have many streams open, and Python keeps text with an emoji at four bytes a character.
_STREAM_PAGE_BYTES = 1024 * 1024
#: How many events a stream's page reads at a time. A stream that keeps up needs one read.
_STREAM_EVENTS_PER_READ = 16


#: The events of a conversation's page, which ``page`` names.
_THREAD_EVENTS_SQL = """
    SELECT e.id, e.job_id, j.turn_no, e.attempt_id, e.seq, e.event_type, e.payload, e.created_at
    FROM page
    JOIN agent_job_events e USING (id)
    JOIN agent_jobs j ON j.id = e.job_id
    ORDER BY e.id
"""
_EVENTS_BY_ID_SQL = f"""
    WITH page AS MATERIALIZED (SELECT id FROM unnest($1::bigint[]) AS id ORDER BY id LIMIT $2)
    {_THREAD_EVENTS_SQL}
"""


class PostgresExecutionQueries(ExecutionQueries):
    """Reading events, attempts and telemetry for one thread or job."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def list_thread_events_after(
        self,
        *,
        job_id: str,
        user_id: str,
        after_id: int = 0,
        limit: int = 500,
    ) -> tuple[list[dict[str, Any]], bool] | None:
        async with self._pool.acquire() as conn:
            thread_id = await _owned_thread(conn, job_id, user_id)
            if thread_id is None:
                return None
            rows, more = await _bounded_page(
                conn,
                f"{THREAD_PAGE_SQL} {_THREAD_EVENTS_SQL}",
                thread_id,
                after_id,
                limit=limit,
            )
        return _thread_events(rows), more

    @override
    async def list_shown_thread_events_after(
        self,
        *,
        job_id: str,
        user_id: str,
        after_id: int = 0,
        limit: int = 500,
    ) -> tuple[list[dict[str, Any]], bool, int] | None:
        async with self._pool.acquire() as conn:
            thread_id = await _owned_thread(conn, job_id, user_id)
            if thread_id is None:
                return None
            search = ShownEvents(conn, thread_id, after_id)
            await search.find(limit)
            # Ends: each time round, the pieces of one more answer stay.
            while ids := search.ids():
                if not search.keeps_answers_whole(ids[:limit][-1]):
                    continue
                rows, _ = await _bounded_page(conn, _EVENTS_BY_ID_SQL, ids, limit=limit)
                last = rows[-1]["id"]
                if last == ids[-1]:
                    return _thread_events(rows), search.more, search.cursor
                if search.keeps_answers_whole(last):
                    return _thread_events(rows), True, last
        return [], search.more, search.cursor

    @override
    async def thread_stats(self, *, job_id: str, user_id: str) -> dict[str, Any] | None:
        # The existing ``(attempt_id, seq)`` index gives each attempt's newest
        # sequence without transferring an event row. A matching versioned
        # rollup is reusable; a stale attempt resumes from its stored state and
        # loads the compact projection of only the events after it, and a
        # missing one loads all of its events. Late snapshot events invalidate
        # the same way as streamed events, without adding work to either insert
        # path.
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                /* thread_stats_rollups */
                WITH owned AS MATERIALIZED (
                    SELECT j.thread_id
                    FROM agent_jobs j
                    JOIN agent_threads t ON t.id = j.thread_id
                    WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
                )
                SELECT owned.thread_id,
                       j.id AS job_id,
                       j.runtime,
                       a.id AS attempt_id,
                       a.started_at,
                       latest.event_seq,
                       rollup.event_seq AS rollup_event_seq,
                       rollup.reducer_version,
                       rollup.rollup,
                       {STALE_STATE_SQL}
                FROM owned
                JOIN agent_jobs j ON j.thread_id = owned.thread_id
                LEFT JOIN agent_attempts a ON a.job_id = j.id
                LEFT JOIN LATERAL (
                    SELECT e.seq AS event_seq
                    FROM agent_job_events e
                    WHERE e.attempt_id = a.id
                    ORDER BY e.seq DESC
                    LIMIT 1
                ) latest ON TRUE
                LEFT JOIN agent_attempt_thread_stats rollup ON rollup.attempt_id = a.id
                ORDER BY j.turn_no, a.id
                """,
                job_id,
                user_id,
            )
            if not rows:
                return None
            job_ids = list(dict.fromkeys(str(row["job_id"]) for row in rows))
            runtimes = {str(row["job_id"]): row["runtime"] for row in rows}
            attempts = [
                {
                    "attempt_id": int(row["attempt_id"]),
                    "job_id": str(row["job_id"]),
                    "started_at": row["started_at"],
                }
                for row in rows
                if row["attempt_id"] is not None
            ]
            rollups, stale = partition_attempt_rollups(rows)
            if stale:
                refreshed = await refresh_attempt_rollups(conn, stale)
                rollups.extend(refreshed)
                await store_attempt_rollups(conn, stale, refreshed)
        return {
            "thread_id": str(rows[0]["thread_id"]),
            "stats": summarize_thread_rollups(
                job_ids=job_ids,
                attempts=attempts,
                rollups=rollups,
                runtimes=runtimes,
            ),
        }

    @override
    async def job_attempts_telemetry(self, *, job_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id AS attempt_id, attempt_no, continuity_mode, context_status,
                       started_at, finished_at
                FROM agent_attempts
                WHERE job_id = $1
                ORDER BY attempt_no
                """,
                job_id,
            )
            return [dict(row) for row in rows]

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
    async def list_events_after(
        self,
        *,
        job_id: str,
        after_id: int = 0,
        limit: int = 500,
    ) -> tuple[list[dict[str, Any]], bool]:
        async with self._pool.acquire() as conn:
            rows, more = await _bounded_page(
                conn,
                """
                SELECT id, job_id, attempt_id, seq, event_type, payload, created_at
                FROM agent_job_events
                WHERE job_id = $1 AND id > $2
                ORDER BY id
                LIMIT $3
                """,
                job_id,
                after_id,
                limit=limit,
            )
        return [_stream_event(row) for row in rows], more

    @override
    async def job_stream_page(
        self, *, job_id: str, user_id: str, after_id: int, limit: int
    ) -> tuple[list[dict[str, Any]], JobStreamState, bool] | None:
        # A stream reads on every event its job stores, and reading the page and
        # the state apart cost two pool checkouts and two statements a wake-up.
        # One statement also gives both from the same snapshot. A longer page takes
        # several, and its state is the last one's.
        events: list[dict[str, Any]] = []
        size = 0
        async with self._pool.acquire() as conn:
            while True:
                wanted = min(_STREAM_EVENTS_PER_READ, limit - len(events))
                read = await self._read_stream(conn, job_id, user_id, after_id, wanted)
                if read is None:
                    return None
                found, state = read
                for event in found:
                    events.append(event)
                    size += len((event["payload_json"] or "").encode())
                    if size >= _STREAM_PAGE_BYTES or len(events) >= limit:
                        return events, state, True
                if len(found) < wanted:
                    return events, state, False
                after_id = events[-1]["id"]

    @staticmethod
    async def _read_stream(
        conn: Any, job_id: str, user_id: str, after_id: int, limit: int
    ) -> tuple[list[dict[str, Any]], JobStreamState] | None:
        """The owned job's next events, at most ``limit``, and its state in the same snapshot."""
        rows = await conn.fetch(
            """
            SELECT j.state, j.published_pr_url,
                   e.id, e.job_id, e.attempt_id, e.seq, e.event_type, e.payload, e.created_at
            FROM agent_jobs j
            LEFT JOIN LATERAL (
                SELECT id, job_id, attempt_id, seq, event_type, payload, created_at
                FROM agent_job_events
                WHERE job_id = j.id AND id > $3
                ORDER BY id
                LIMIT $4
            ) e ON TRUE
            WHERE j.id = $1 AND j.user_id = $2
            ORDER BY e.id
            """,
            job_id,
            user_id,
            after_id,
            limit,
        )
        if not rows:
            return None
        state = JobStreamState(rows[0]["state"], rows[0]["published_pr_url"])
        return [_stream_event(row) for row in rows if row["id"] is not None], state


async def _bounded_page(
    conn: Any, statement: str, *args: Any, limit: int, max_bytes: int = EVENT_PAGE_BYTES
) -> tuple[list[Any], bool]:
    """The statement's rows up to ``limit`` or ``max_bytes``, and whether more may follow.

    Through a cursor, so that few payloads are printed and sent that the page does not take.
    """
    rows: list[Any] = []
    size = 0
    async with conn.transaction(readonly=True):
        async for row in conn.cursor(statement, *args, limit, prefetch=_EVENTS_PER_READ):
            rows.append(row)
            size += len((row["payload"] or "").encode())
            if size >= max_bytes:
                return rows, True
    return rows, len(rows) == limit


async def _owned_thread(conn: Any, job_id: str, user_id: str) -> str | None:
    """The conversation of the caller's job, unless it is deleted."""
    thread_id: str | None = await conn.fetchval(
        "SELECT j.thread_id FROM agent_jobs j "
        "JOIN agent_threads t ON t.id = j.thread_id "
        "WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL",
        job_id,
        user_id,
    )
    return thread_id


def _thread_events(rows: list[Any]) -> list[dict[str, Any]]:
    return [{**_stream_event(row), "turn_no": row["turn_no"]} for row in rows]


def _stream_event(row: Any) -> dict[str, Any]:
    """One stored event as a page of events or the job's event stream sends it.

    ``payload_json`` is the ``jsonb`` text as asyncpg hands it over, one line of JSON, which both
    splice into what they send. Not cast in the statement: a cast in the page's subquery
    prints every payload its scan reads, before the limit.
    """
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "attempt_id": row["attempt_id"],
        "seq": row["seq"],
        "event_type": row["event_type"],
        "payload_json": row["payload"],
        "created_at": row["created_at"],
    }

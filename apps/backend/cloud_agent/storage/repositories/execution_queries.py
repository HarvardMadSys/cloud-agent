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
        # The page's ids are picked first (issue #810): the events of a thread
        # are interleaved with every other thread's in `agent_job_events`, so
        # ordering the full remaining scan fetched nearly every heap row to keep
        # the first page's worth. Only the picked rows' payloads are fetched.
        #
        # The ids are picked per job, on the `(job_id, id)` index, so that a
        # page costs about its own size: ordering all of the thread's remaining
        # ids made every page cost the rest of the thread, and reading a long
        # history quadratic.
        #
        # - `bound` caps the page. Any `limit` of the thread's ids after the
        #   cursor put the page at or below the largest of them; it takes them
        #   turn by turn from the cursor's turn (from the first turn when the
        #   cursor is 0), where the next ids normally are. It is NULL, and
        #   nothing is capped, when those turns hold fewer, or when the cursor
        #   is not one of the thread's events.
        # - `page` takes each job's first `limit` ids after the cursor, under
        #   the cap, then the first `limit` of all of those. Each id of the page
        #   is among its own job's first `limit`, so this is the page an ordered
        #   read of every remaining id gives. Every job is probed, because an
        #   earlier turn can write an event after a later turn's.
        async with self._pool.acquire() as conn:
            thread_id = await conn.fetchval(
                "SELECT j.thread_id FROM agent_jobs j "
                "JOIN agent_threads t ON t.id = j.thread_id "
                "WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL",
                job_id,
                user_id,
            )
            if thread_id is None:
                return None
            rows, more = await _bounded_page(
                conn,
                """
                WITH bound AS MATERIALIZED (
                    SELECT CASE WHEN count(*) = $3 THEN max(taken.id) END AS id
                    FROM (
                        SELECT own.id
                        FROM agent_jobs j
                        CROSS JOIN LATERAL (
                            SELECT own.id
                            FROM agent_job_events own
                            WHERE own.job_id = j.id AND own.id > $2
                            ORDER BY own.id
                            LIMIT $3
                        ) own
                        WHERE j.thread_id = $1
                          AND j.turn_no >= COALESCE(
                              (
                                  SELECT c.turn_no
                                  FROM agent_job_events ce
                                  JOIN agent_jobs c ON c.id = ce.job_id
                                  WHERE ce.id = $2 AND c.thread_id = $1
                              ),
                              CASE WHEN $2 = 0 THEN 1 END
                          )
                        ORDER BY j.turn_no
                        LIMIT $3
                    ) taken
                ),
                page AS MATERIALIZED (
                    SELECT e.id
                    FROM agent_jobs j
                    CROSS JOIN LATERAL (
                        SELECT own.id
                        FROM agent_job_events own
                        WHERE own.job_id = j.id AND own.id > $2
                          AND own.id <= COALESCE((SELECT id FROM bound), 9223372036854775807)
                        ORDER BY own.id
                        LIMIT $3
                    ) e
                    WHERE j.thread_id = $1
                    ORDER BY e.id
                    LIMIT $3
                )
                SELECT e.id,
                       e.job_id,
                       j.turn_no,
                       e.attempt_id,
                       e.seq,
                       e.event_type,
                       e.payload,
                       e.created_at
                FROM page
                JOIN agent_job_events e USING (id)
                JOIN agent_jobs j ON j.id = e.job_id
                ORDER BY e.id
                """,
                thread_id,
                after_id,
                limit=limit,
            )
        return [{**_stream_event(row), "turn_no": row["turn_no"]} for row in rows], more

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
    async def trajectory_timings(
        self, *, job_ids: list[str], user_id: str, max_attempts: int
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                WITH requested AS MATERIALIZED (
                    SELECT job_id, position
                    FROM unnest($1::text[]) WITH ORDINALITY AS request(job_id, position)
                ),
                owned AS MATERIALIZED (
                    SELECT request.job_id, request.position
                    FROM requested request
                    JOIN agent_jobs job ON job.id = request.job_id
                    JOIN agent_threads thread ON thread.id = job.thread_id
                    WHERE job.user_id = $2 AND thread.deleted_at IS NULL
                ),
                attempts AS MATERIALIZED (
                    SELECT owned.position, attempt.job_id,
                           attempt.id AS attempt_id, attempt.attempt_no,
                           attempt.continuity_mode, attempt.context_status,
                           attempt.started_at, attempt.finished_at
                    FROM owned
                    JOIN agent_attempts attempt ON attempt.job_id = owned.job_id
                ),
                tools AS MATERIALIZED (
                    SELECT call.attempt_id, COUNT(*) AS call_count,
                           BOOL_AND(call.timing_source = 'exact') AS all_exact
                    FROM attempts attempt
                    JOIN agent_tool_call_resources call
                        ON call.attempt_id = attempt.attempt_id
                    GROUP BY call.attempt_id
                ),
                counts AS (
                    SELECT (SELECT COUNT(*) FROM owned) AS owned_count,
                           (SELECT COUNT(*) FROM attempts) AS attempt_count
                )
                SELECT counts.owned_count, counts.attempt_count,
                       timing.position, timing.job_id,
                       timing.attempt_id, timing.attempt_no,
                       timing.continuity_mode, timing.context_status,
                       timing.started_at, timing.finished_at,
                       timing.tool_time_ms, timing.tool_calls_truncated,
                       timing.tool_timing_exact
                FROM counts
                LEFT JOIN LATERAL (
                    SELECT attempt.position, attempt.job_id,
                           attempt.attempt_id, attempt.attempt_no,
                           attempt.continuity_mode, attempt.context_status,
                           attempt.started_at, attempt.finished_at,
                           resources.tool_time_ms,
                           COALESCE(resources.tool_calls_truncated, FALSE)
                               AS tool_calls_truncated,
                           COALESCE(tools.call_count > 0 AND tools.all_exact, FALSE)
                               AS tool_timing_exact
                    FROM attempts attempt
                    LEFT JOIN agent_attempt_resources resources
                        ON resources.attempt_id = attempt.attempt_id
                    LEFT JOIN tools ON tools.attempt_id = attempt.attempt_id
                    ORDER BY attempt.position, attempt.attempt_no, attempt.attempt_id
                    LIMIT $3
                ) timing ON counts.owned_count = cardinality($1)
                    AND counts.attempt_count <= $3
                ORDER BY timing.position NULLS LAST,
                         timing.attempt_no NULLS LAST,
                         timing.attempt_id NULLS LAST
                """,
                job_ids,
                user_id,
                max_attempts,
            )
        first = rows[0]
        return {
            "owned_count": int(first["owned_count"]),
            "attempt_count": int(first["attempt_count"]),
            "attempts": [dict(row) for row in rows if row["attempt_id"] is not None],
        }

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
    async def job_turn_telemetry(
        self, *, job_id: str, attempt_id: int | None = None
    ) -> dict[str, Any] | None:
        async with (
            self._pool.acquire() as conn,
            conn.transaction(
                isolation="repeatable_read",
                readonly=True,
            ),
        ):
            row = await conn.fetchrow(
                """
                SELECT a.id AS attempt_id, a.attempt_no,
                       a.continuity_mode, a.context_status,
                       a.started_at, a.finished_at,
                       r.cpu_usec, r.mem_peak_bytes, r.mem_avg_bytes,
                       r.io_read_bytes, r.io_write_bytes,
                       r.net_rx_bytes, r.net_tx_bytes,
                       r.sample_count, r.coverage, r.sampler_version, r.tool_time_ms,
                       r.process_observer,
                       COALESCE(r.process_observation_complete, FALSE)
                           AS process_observation_complete,
                       COALESCE(r.process_events_lost, 0) AS process_events_lost,
                       COALESCE(r.processes_truncated, FALSE) AS processes_truncated,
                       COALESCE(r.tool_calls_truncated, FALSE) AS tool_calls_truncated,
                       r.turn_summary, r.turn_summary_received_at,
                       (a.status <> 'running') AS attempt_terminal
                FROM agent_attempts a
                LEFT JOIN agent_attempt_resources r ON r.attempt_id = a.id
                WHERE a.job_id = $1
                  AND ($2::bigint IS NULL OR a.id = $2)
                ORDER BY a.attempt_no DESC
                LIMIT 1
                """,
                job_id,
                attempt_id,
            )
            if row is None:
                return None
            telemetry = dict(row)
            telemetry["turn_summary"] = load_json(telemetry.get("turn_summary"))
            calls = await conn.fetch(
                """
                SELECT call_seq, tool_use_id, tool_name,
                       timing_source, duration_ms,
                       sample_count, overlap_n, measured_span_ms,
                       cpu_usec_exclusive, cpu_usec_shared,
                       mem_peak_exclusive_bytes, mem_peak_shared_bytes, process_count,
                       process_cpu_usec, process_mem_peak_bytes,
                       process_io_read_bytes, process_io_write_bytes,
                       process_resources_partial
                FROM agent_tool_call_resources
                WHERE attempt_id = $1
                ORDER BY call_seq
                """,
                telemetry["attempt_id"],
            )
            telemetry["tool_calls"] = [dict(call) for call in calls]
            processes = await conn.fetch(
                """
                SELECT process_seq, uid, pid, tgid, ppid, comm, executable,
                       started_offset_ms, duration_ms, exit_code,
                       observed_fork, observed_exec, observed_exit, tool_call_seqs,
                       cpu_usec, mem_peak_bytes, io_read_bytes, io_write_bytes,
                       io_rchar_bytes, io_wchar_bytes
                FROM agent_process_observations
                WHERE attempt_id = $1
                ORDER BY process_seq
                """,
                telemetry["attempt_id"],
            )
            telemetry["processes"] = [dict(process) for process in processes]
            return telemetry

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
    conn: Any, statement: str, *args: Any, limit: int
) -> tuple[list[Any], bool]:
    """The statement's rows up to ``limit`` or ``EVENT_PAGE_BYTES``, and whether more may follow.

    Through a cursor, so that few payloads are printed and sent that the page does not take.
    """
    rows: list[Any] = []
    size = 0
    async with conn.transaction(readonly=True):
        async for row in conn.cursor(statement, *args, limit, prefetch=_EVENTS_PER_READ):
            rows.append(row)
            size += len((row["payload"] or "").encode())
            if size >= EVENT_PAGE_BYTES:
                return rows, True
    return rows, len(rows) == limit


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

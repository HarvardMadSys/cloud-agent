"""The trajectories of ended attempts that have none, made from what was stored of them.

Those are the attempts from before there were records, the few whose log would have lacked
something (``cloud_agent.storage._sql.trajectory_events``), and those whose log an earlier release
made. The last keep the log they have until the new one takes its place. It goes when hosts write
records themselves and every older attempt is converted.
"""

from __future__ import annotations

from asyncio import CancelledError, to_thread
from collections import Counter
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.trajectory import ConversionPass
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.attempt_totals import keep_totals
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.trajectory import append_records, read_spans
from cloud_agent.storage._sql.trajectory_events import forget_records, read_stored
from cloud_agent_shared.trajectory.events.reader import LOG_VERSION, EventReader
from cloud_agent_shared.trajectory.events.resources import TURN_STARTED, resource_records
from cloud_agent_shared.trajectory.records import ATTEMPT, Note

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from cloud_agent_shared.trajectory.records import Record
    from cloud_agent_shared.trajectory.spans import Span

    type Look = Callable[[str, Mapping[str, Any], Sequence[Record]], None]

logger = get_logger(__name__)

#: A database that does not answer, which says nothing about the attempt being converted.
NO_DATABASE = (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, OSError)

#: Events read at once.
_PAGE = 1_000

#: How often an attempt is tried that the pass's deadline cuts off. One pass may have been slow, or
#: had begun the attempt late.
_MOST_CUTS = 3

#: What tells whether the attempt ``a`` lacks its log.
STORED_SQL = """
    LEFT JOIN LATERAL (
        SELECT seq, created_at FROM agent_job_events
        WHERE attempt_id = a.id ORDER BY seq DESC LIMIT 1
    ) event ON TRUE
    LEFT JOIN LATERAL (
        SELECT stored_at FROM agent_records WHERE attempt_id = a.id ORDER BY seq DESC LIMIT 1
    ) record ON TRUE
    LEFT JOIN agent_attempt_resources report ON report.attempt_id = a.id
    LEFT JOIN agent_spans own ON own.attempt_id = a.id AND own.no = 0
"""
#: It has none or no totals, one that an earlier release made, or one older than the newest of its
#: events or of its windows, each of which leaves a record in its own transaction. Nothing dates a
#: report, but it leaves facts of the attempt. A log that a host wrote is the only copy.
LACKS_SQL = f"""
    a.status <> 'running'
    AND a.uploads IS NULL
    AND event.seq IS NOT NULL
    AND (a.log_version < {LOG_VERSION}
         OR record.stored_at IS NULL
         OR NOT EXISTS (SELECT FROM agent_attempt_totals WHERE attempt_id = a.id)
         OR record.stored_at < GREATEST(event.created_at, report.turn_summary_received_at)
         OR report.process_observer IS NOT NULL
            AND (own.facts ? 'process_observation_complete') IS NOT TRUE)
"""

#: It has a log that its host wrote, whose sums an earlier release made. Only they are made again.
_OLD_SUMS_SQL = f"""
    a.status <> 'running' AND a.uploads IS NOT NULL AND a.log_version < {LOG_VERSION}
"""

#: Bounded by ids, so a pass costs the same on any history. What an attempt costs is the events that
#: are read for it, or the spans that are summed up if its host wrote its log. Those are numbered
#: from 1, beside the attempt's own.
_UNCONVERTED_SQL = f"""
    /* trajectory_conversion_unsettled */
    WITH recent AS (
        SELECT a.id, a.status, a.log_version, a.uploads
        FROM agent_attempts a
        WHERE $1::bigint IS NULL OR a.id < $1
        ORDER BY a.id DESC
        LIMIT $2
    )
    SELECT bounds.oldest, bounds.attempts, lacking.*
    FROM (SELECT MIN(id) AS oldest, COUNT(*) AS attempts FROM recent) bounds
    LEFT JOIN LATERAL (
        SELECT a.id AS attempt_id, COALESCE(event.seq, 0) AS event_seq,
               CASE WHEN a.uploads IS NULL THEN event.seq
                    ELSE (SELECT COALESCE(MAX(no), 0) + 1 FROM agent_spans WHERE attempt_id = a.id)
               END AS cost
        FROM recent a {STORED_SQL}
        WHERE ({LACKS_SQL}) OR ({_OLD_SUMS_SQL})
    ) lacking ON TRUE
    ORDER BY lacking.attempt_id DESC
"""

#: The attempt, unless another process converts it or has done so since the window was read.
_LOCK_SQL = f"""
    SELECT j.runtime, a.uploads IS NOT NULL AS by_its_host
    FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id {STORED_SQL}
    WHERE a.id = $1 AND (({LACKS_SQL}) OR ({_OLD_SUMS_SQL}))
    FOR UPDATE OF a SKIP LOCKED
"""

_CONVERTED_SQL = f"UPDATE agent_attempts SET log_version = {LOG_VERSION} WHERE id = $1"

_EVENTS_SQL = """
    SELECT seq, event_type, payload, occurred_at, created_at
    FROM agent_job_events
    WHERE attempt_id = $1 AND seq > $2
    ORDER BY seq
    LIMIT $3
"""

_REPORT_SQL = "SELECT * FROM agent_attempt_resources WHERE attempt_id = $1"
_CALLS_SQL = "SELECT * FROM agent_tool_call_resources WHERE attempt_id = $1 ORDER BY call_seq"
_PROCESSES_SQL = """
    SELECT * FROM agent_process_observations WHERE attempt_id = $1 ORDER BY process_seq
"""


class PostgresTrajectoryConversion:
    """Makes the logs that ended attempts lack, each in one transaction."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._pool = pool
        #: Attempts that failed or were cut off too often, and their newest event then: left alone
        #: until they have another, or one would hold up those behind it on every pass.
        self._given_up: dict[int, int] = {}
        #: How often a pass's deadline has cut off an attempt.
        self._cut_off: Counter[int] = Counter()

    async def convert(self, *, before: int | None, window: int, max_events: int) -> ConversionPass:
        """Convert what lacks a whole log among one window of attempts, newest first.

        The window is the ``window`` newest attempts with an id under ``before``, or of all. A
        running attempt is left alone. No further attempt is started once ``max_events`` events
        were read or spans summed up; one that was started is finished.
        """
        # The rows are the window's attempts that lack something, each with the window's bounds. One
        # row has the bounds alone when none does.
        rows = await self._pool.fetch(_UNCONVERTED_SQL, before, window)
        lacking = [
            row
            for row in rows
            if row["attempt_id"] is not None
            and self._given_up.get(row["attempt_id"]) != row["event_seq"]
        ]
        events = done = 0
        for row in lacking:
            if events >= max_events:
                break
            attempt_id = row["attempt_id"]
            try:
                # A connection for each attempt: a backlog must not keep one from the requests.
                async with self._pool.acquire() as conn:
                    await _convert(conn, attempt_id)
            except NO_DATABASE:
                raise
            except CancelledError:
                self._cut_off[attempt_id] += 1
                if self._cut_off[attempt_id] >= _MOST_CUTS:
                    self._give_up(attempt_id, row["event_seq"])
                raise
            except Exception:
                self._give_up(attempt_id, row["event_seq"])
                logger.warning(
                    "agent_trajectory_conversion_failed",
                    exc_info=True,
                    extra={"attempt_id": attempt_id},
                )
            else:
                self._given_up.pop(attempt_id, None)
                self._cut_off.pop(attempt_id, None)
            events += row["cost"]
            done += 1
        return ConversionPass(
            events=events,
            attempts=done,
            settled=done == len(lacking),
            oldest=rows[0]["oldest"] if rows[0]["attempts"] == window else None,
        )

    def _give_up(self, attempt_id: int, event_seq: int) -> None:
        self._given_up[attempt_id] = event_seq
        self._cut_off.pop(attempt_id, None)


async def _convert(conn: Any, attempt_id: int) -> None:
    async with conn.transaction():
        attempt = await conn.fetchrow(_LOCK_SQL, attempt_id)
        if attempt is None:
            return
        if not attempt["by_its_host"]:
            await forget_records(conn, attempt_id)
            await make_records(conn, attempt_id, attempt["runtime"])
        await keep_totals(conn, attempt_id)
        await conn.execute(_CONVERTED_SQL, attempt_id)


async def make_records(conn: Any, attempt_id: int, runtime: str, look: Look | None = None) -> None:
    """Write the log that the attempt's events and reports make. It has none yet.

    ``look`` is shown what each of them said and the records of it.
    """
    await _convert_events(conn, attempt_id, runtime, look)
    await _convert_resources(conn, attempt_id, look)


async def _convert_events(conn: Any, attempt_id: int, runtime: str, look: Look | None) -> None:
    reader, after = EventReader(runtime), 0
    while rows := await conn.fetch(_EVENTS_SQL, attempt_id, after, _PAGE):
        records = await to_thread(_read, reader, rows, look)
        await append_records(conn, attempt_id, records, sum_up=False)
        after = rows[-1]["seq"]


def _read(reader: EventReader, rows: Sequence[Any], look: Look | None) -> list[Record]:
    records: list[Record] = []
    for row in rows:
        payload, at = load_json(row["payload"]), row["occurred_at"]
        event = ReportedEvent(row["event_type"], payload, occurred_at=at)
        read_stored(reader, event, row["created_at"])
        made = reader.take()
        if look is not None:
            look(row["event_type"], payload or {}, made)
        records += made
    return records


async def _convert_resources(conn: Any, attempt_id: int, look: Look | None) -> None:
    report = await conn.fetchrow(_REPORT_SQL, attempt_id)
    if report is None:
        return
    window = load_json(report["turn_summary"])
    if window:
        note = Note(no=ATTEMPT, facts={"member_window": window})
        if look is not None:
            look("member_window", window, [note])
        await append_records(conn, attempt_id, [note], sum_up=False)
    calls = [_said(row) for row in await conn.fetch(_CALLS_SQL, attempt_id)]
    processes = [_said(row) for row in await conn.fetch(_PROCESSES_SQL, attempt_id)]
    measured = report["sample_count"] or report["process_observer"]
    if window and not (calls or processes or measured or report["tool_time_ms"] is not None):
        # The row was made for the window, before any report or without one.
        return
    spans = await read_spans(conn, attempt_id)
    said = _said(report, "turn_summary", "turn_summary_seq", "turn_summary_received_at")
    said |= {"tool_calls": calls, "processes": processes}
    records = await to_thread(
        resource_records,
        said,
        [span for span in spans.values() if span.kind == "tool" or _starts_the_turn(span)],
        last_no=max(spans),
    )
    if look is not None:
        look("report", said, records)
    await append_records(conn, attempt_id, records, sum_up=False)


def _starts_the_turn(span: Span) -> bool:
    return span.kind == "event" and span.name == TURN_STARTED


def _said(row: Mapping[str, Any], *other: str) -> dict[str, Any]:
    """What a host reported, without the columns the control plane has beside it."""
    ours = {"attempt_id", "job_id", "created_at", *other}
    if not row.get("sample_count"):
        # The defaults of a report without samples, as every one is since sandboxes are shared.
        ours |= {"sample_count", "coverage", "overlap_n"}
    return {name: value for name, value in row.items() if name not in ours}

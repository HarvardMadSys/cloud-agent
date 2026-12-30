"""Records of what an attempt just stored, in the transaction that stored it.

It goes when hosts write records themselves (``cloud_agent.domain.trajectory_events``). Until then
an attempt whose log would lack something has none, for a log with a hole looks whole.
"""

from __future__ import annotations

from asyncio import to_thread
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.trajectory_events import OWNER_STOPPED, EventReader, named_ids
from cloud_agent.domain.trajectory_resources import REPORT, TURN_STARTED, resource_records
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.attempt_totals import keep_totals
from cloud_agent.storage._sql.trajectory import append_records, span_of_row
from cloud_agent_shared.trajectory.records import ATTEMPT, Note

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping, Sequence
    from datetime import datetime

    from cloud_agent.domain.execution import ReportedEvent
    from cloud_agent_shared.trajectory.records import Clock

logger = get_logger(__name__)

#: Spans that a reader of an upload is given. Turns have a few open ones; without a bound, a turn
#: that opens calls and never ends them would make each upload slower than the one before.
_MOST_KNOWN = 1_000


def whole_sql(attempt: str, *, older: str = "TRUE") -> str:
    """Whether the log of ``attempt`` has all its events, or those that are ``older``.

    An event leaves a record in its own transaction, which is later than the event's time. One that
    a control plane of an earlier release stored leaves none. That event has the time its
    transaction began, so it is missed if a newer control plane wrote to the same attempt while it
    waited for the lock.
    """
    return f"""
        COALESCE((SELECT created_at FROM agent_job_events
                  WHERE attempt_id = {attempt} AND {older} ORDER BY seq DESC LIMIT 1), '-infinity')
        <= COALESCE((SELECT stored_at FROM agent_records
                     WHERE attempt_id = {attempt} ORDER BY seq DESC LIMIT 1), '-infinity')
    """


_IS_WHOLE_SQL = f"SELECT {whole_sql('$1')}"

#: What a reader of the events ``$2`` and later needs to know: one row at least, without a span when
#: there is none, and at most ``$5``. No row if the log is not whole.
_KNOWN_SQL = f"""
    WITH running AS (
        SELECT no, parent, kind, facts->>'about_task' AS about_task
        FROM agent_spans WHERE attempt_id = $1 AND ended IS NULL
    )
    SELECT j.runtime, now() AS stored_at, s.*,
           (SELECT COALESCE(MAX(no), 0) FROM agent_spans WHERE attempt_id = $1) AS last_no
    FROM agent_attempts a
    JOIN agent_jobs j ON j.id = a.job_id
    LEFT JOIN agent_spans s ON s.attempt_id = a.id
         AND (s.no = 0 OR s.ended IS NULL
              OR s.no IN (SELECT parent FROM running)
              OR s.parent IN (SELECT no FROM running WHERE kind = 'answer')
              OR s.facts->>'call_id' = ANY($3::text[])
              OR s.facts->>'response_id' = ANY($3::text[])
              OR s.facts->>'task_id' = ANY($3::text[])
              OR s.facts->>'task_id' IN (SELECT about_task FROM running)
              OR s.name = $4
              OR s.no = (SELECT no FROM agent_spans
                         WHERE attempt_id = $1 AND agent IS NULL
                               AND kind IN ('text', 'thinking', 'tool', 'message')
                         ORDER BY no DESC LIMIT 1))
    WHERE a.id = $1
      AND {whole_sql("$1", older="id < $2")}
    LIMIT $5
"""

_FORGET_SQL = """
    WITH spans AS (DELETE FROM agent_spans WHERE attempt_id = $1),
         totals AS (DELETE FROM agent_attempt_totals WHERE attempt_id = $1)
    DELETE FROM agent_records WHERE attempt_id = $1
"""

#: The attempt's calls and its event ``$3``, whether it has a report with the key ``$2``, and its
#: last span's number: one row at least, without a span when there is none. No row if the log is not
#: whole.
_CALLS_SQL = f"""
    SELECT s.*, a.last_no, a.reported
    FROM (SELECT COALESCE(MAX(no), 0) AS last_no,
                 EXISTS (SELECT FROM agent_records
                         WHERE attempt_id = $1 AND no = 0 AND value->'data' ? $2) AS reported
          FROM agent_spans WHERE attempt_id = $1) a
    LEFT JOIN agent_spans s ON s.attempt_id = $1
         AND (s.kind = 'tool' OR s.kind = 'event' AND s.name = $3)
    WHERE {whole_sql("$1")}
"""


async def record_events(
    conn: Any, attempt_id: int, events: Sequence[ReportedEvent], *, first_id: int
) -> None:
    """Add what ``events`` say to the attempt's log. ``first_id`` is the first one's id.

    The caller holds the attempt's row lock and has just stored them, as for every function here.
    """
    async with _recording(conn, attempt_id):
        rows = await conn.fetch(
            _KNOWN_SQL, attempt_id, first_id, named_ids(events), OWNER_STOPPED, _MOST_KNOWN + 1
        )
        if not 0 < len(rows) <= _MOST_KNOWN:
            await forget_records(conn, attempt_id)
            return
        spans = [span_of_row(row) for row in rows if row["no"] is not None]
        reader = EventReader(rows[0]["runtime"], spans, last_no=rows[0]["last_no"])
        for event in events:
            read_stored(reader, event, rows[0]["stored_at"])
        await append_records(conn, attempt_id, reader.take())


async def record_resources(conn: Any, attempt_id: int, report: Mapping[str, Any]) -> None:
    """Add the attempt's resource report to its log."""
    async with _recording(conn, attempt_id):
        rows = await conn.fetch(_CALLS_SQL, attempt_id, REPORT, TURN_STARTED)
        if not rows or rows[0]["reported"]:
            # Of two reports the later counts. The log is made anew once the attempt is over.
            await forget_records(conn, attempt_id)
            return
        spans = [span_of_row(row) for row in rows if row["no"] is not None]
        # A thread, because a report of thousands of processes takes a tenth of a second.
        records = await to_thread(resource_records, report, spans, last_no=rows[0]["last_no"])
        await append_records(conn, attempt_id, records)


async def record_member_window(conn: Any, attempt_id: int, summary: Mapping[str, Any]) -> None:
    """Add what one member's part in a shared sandbox used so far to the attempt's log."""
    async with _recording(conn, attempt_id):
        if await conn.fetchval(_IS_WHOLE_SQL, attempt_id):
            note = Note(no=ATTEMPT, facts={"member_window": summary})
            await append_records(conn, attempt_id, [note])
        else:
            await forget_records(conn, attempt_id)


async def record_end(conn: Any, attempt_id: int) -> None:
    """Keep what the attempt adds up to, now that it is over."""
    try:
        async with conn.transaction():
            await keep_totals(conn, attempt_id)
    except Exception:
        logger.exception("Attempt %s is added up whenever it is read", attempt_id)


def read_stored(reader: EventReader, event: ReportedEvent, stored_at: datetime) -> None:
    """Read an event that was stored at ``stored_at``, or keep it as it came if that fails.

    One without a time of its own, as older hosts send them, has the time it was stored.
    """
    clock: Clock = "read"
    if event.occurred_at is None:
        event, clock = event._replace(occurred_at=stored_at), "stored"
    try:
        reader.read(event, clock=clock)
    except Exception:
        logger.exception("An event of type %s cannot be read", event.event_type)
        reader.set_aside(event)


async def forget_records(conn: Any, attempt_id: int) -> None:
    """Leave the attempt without a log. Its events say it all."""
    await conn.execute(_FORGET_SQL, attempt_id)


@asynccontextmanager
async def _recording(conn: Any, attempt_id: int) -> AsyncIterator[None]:
    """Recording never fails a turn: whatever goes wrong only costs the attempt its log."""
    try:
        async with conn.transaction():
            yield
    except Exception:
        logger.exception("Attempt %s is left without a log", attempt_id)
        await forget_records(conn, attempt_id)

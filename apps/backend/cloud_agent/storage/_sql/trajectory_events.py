"""Records of what an attempt just stored, in the transaction that stored it.

It goes when hosts write records themselves (``cloud_agent.domain.trajectory_events``). Until then
an attempt whose log would lack something has none, for a log with a hole looks whole.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.trajectory_events import OWNER_STOPPED, EventReader, named_ids
from cloud_agent.domain.trajectory_resources import MEMBER_WINDOW, REPORT, resource_records
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.trajectory import append_records, span_of_row
from cloud_agent_shared.trajectory.records import ATTEMPT, Note

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping, Sequence

    from cloud_agent.domain.execution import ReportedEvent
    from cloud_agent_shared.trajectory.records import Clock

logger = get_logger(__name__)

#: What a reader of the events ``$2`` and later needs to know: one row at least, without a span when
#: there is none. No row if the log lacks an older event, which a control plane of an earlier
#: release stored: each event leaves a record, stored at the same time.
_KNOWN_SQL = """
    WITH running AS (
        SELECT no, parent, kind FROM agent_spans WHERE attempt_id = $1 AND ended IS NULL
    )
    SELECT j.runtime, s.*,
           (SELECT COALESCE(MAX(no), 0) FROM agent_spans WHERE attempt_id = $1) AS last_no
    FROM agent_attempts a
    JOIN agent_jobs j ON j.id = a.job_id
    LEFT JOIN agent_spans s ON s.attempt_id = a.id
         AND (s.no = 0 OR s.ended IS NULL
              OR s.no IN (SELECT parent FROM running)
              OR s.parent IN (SELECT no FROM running WHERE kind = 'answer')
              OR s.facts->>'call_id' = ANY($3::text[])
              OR s.facts->>'response_id' = ANY($3::text[])
              OR s.name = $4)
    WHERE a.id = $1
      AND COALESCE((SELECT created_at FROM agent_job_events
                    WHERE attempt_id = $1 AND id < $2 ORDER BY seq DESC LIMIT 1), '-infinity')
          <= COALESCE((SELECT stored_at FROM agent_records
                       WHERE attempt_id = $1 ORDER BY seq DESC LIMIT 1), '-infinity')
"""


_FORGET_SQL = """
    WITH spans AS (DELETE FROM agent_spans WHERE attempt_id = $1)
    DELETE FROM agent_records WHERE attempt_id = $1
"""


_CALLS_SQL = """
    SELECT s.*, a.last_no, a.reported
    FROM (SELECT COALESCE(MAX(no), 0) AS last_no,
                 EXISTS (SELECT FROM agent_records
                         WHERE attempt_id = $1 AND no = 0 AND value->'data' ? $2) AS reported
          FROM agent_spans WHERE attempt_id = $1) a
    LEFT JOIN agent_spans s ON s.attempt_id = $1 AND s.kind = 'tool'
    WHERE EXISTS (SELECT FROM agent_records WHERE attempt_id = $1)
"""


async def record_events(
    conn: Any, attempt_id: int, events: Sequence[ReportedEvent], *, first_id: int
) -> None:
    """Add what ``events`` say to the attempt's log. ``first_id`` is the first one's id.

    The caller holds the attempt's row lock and has just stored them, as for every function here.
    """
    async with _recording(conn, attempt_id):
        rows = await conn.fetch(_KNOWN_SQL, attempt_id, first_id, named_ids(events), OWNER_STOPPED)
        if not rows:
            await forget_records(conn, attempt_id)
            return
        spans = [span_of_row(row) for row in rows if row["no"] is not None]
        reader = EventReader(rows[0]["runtime"], spans, last_no=rows[0]["last_no"])
        for event in events:
            read_whole(reader, event)
        await append_records(conn, attempt_id, reader.take())


async def record_resources(conn: Any, attempt_id: int, report: Mapping[str, Any]) -> None:
    """Add the attempt's resource report to its log, if it has one."""
    async with _recording(conn, attempt_id):
        rows = await conn.fetch(_CALLS_SQL, attempt_id, REPORT)
        if not rows:
            return
        if rows[0]["reported"]:
            # The later report counts. The log is made anew from it once the attempt is over.
            await forget_records(conn, attempt_id)
            return
        calls = [span_of_row(row) for row in rows if row["no"] is not None]
        records = resource_records(report, calls, last_no=rows[0]["last_no"])
        await append_records(conn, attempt_id, records)


async def record_member_window(conn: Any, attempt_id: int, summary: Mapping[str, Any]) -> None:
    """Add what one member's part in a shared sandbox used so far to the attempt's log."""
    async with _recording(conn, attempt_id):
        if await conn.fetchval(
            "SELECT EXISTS (SELECT FROM agent_records WHERE attempt_id = $1)", attempt_id
        ):
            note = Note(no=ATTEMPT, data={MEMBER_WINDOW: summary})
            await append_records(conn, attempt_id, [note])


def read_whole(reader: EventReader, event: ReportedEvent, *, clock: Clock = "read") -> None:
    """Read ``event``, or keep it as it came if that fails."""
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

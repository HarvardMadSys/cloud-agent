"""Records of the events an attempt just stored, in the transaction that stored them.

It goes when hosts write records themselves (``cloud_agent.domain.trajectory_events``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.trajectory_events import OWNER_STOPPED, EventReader, named_ids
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.trajectory import append_records, span_of_row

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.execution import ReportedEvent

logger = get_logger(__name__)

#: What a reader of the events ``$2`` and later needs to know, unless the attempt has older events
#: and no log: a log that began in its middle would look whole. Always one row, without a span when
#: there is none.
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
      AND (EXISTS (SELECT FROM agent_records WHERE attempt_id = $1)
           OR NOT EXISTS (SELECT FROM agent_job_events WHERE attempt_id = $1 AND id < $2))
"""


async def record_events(
    conn: Any, attempt_id: int, events: Sequence[ReportedEvent], *, first_id: int
) -> None:
    """Add what ``events`` say to the attempt's log. ``first_id`` is the first one's id.

    The caller holds the attempt's row lock and has just stored them. Recording never fails a turn:
    an attempt whose records cannot be written is left without a log, and its events say it all.
    """
    try:
        async with conn.transaction():
            await _record(conn, attempt_id, events, first_id)
    except Exception:
        logger.exception("Attempt %s is left without a log", attempt_id)
        await conn.execute("DELETE FROM agent_spans WHERE attempt_id = $1", attempt_id)
        await conn.execute("DELETE FROM agent_records WHERE attempt_id = $1", attempt_id)


async def _record(
    conn: Any, attempt_id: int, events: Sequence[ReportedEvent], first_id: int
) -> None:
    rows = await conn.fetch(_KNOWN_SQL, attempt_id, first_id, named_ids(events), OWNER_STOPPED)
    if not rows:
        return
    spans = [span_of_row(row) for row in rows if row["no"] is not None]
    reader = EventReader(rows[0]["runtime"], spans, last_no=rows[0]["last_no"])
    for event in events:
        try:
            reader.read(event)
        except Exception:
            logger.exception("Attempt %s has an event that cannot be read", attempt_id)
            reader.set_aside(event)
    await append_records(conn, attempt_id, reader.records)

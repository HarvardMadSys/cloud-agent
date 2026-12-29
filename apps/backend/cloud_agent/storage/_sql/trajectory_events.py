"""Records of the events an attempt just stored, in the transaction that stored them.

It goes when hosts write records themselves (``cloud_agent.domain.trajectory_events``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.trajectory_events import EventReader, named_ids
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.trajectory import append_records, span_of_row

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.execution import ReportedEvent
    from cloud_agent_shared.trajectory.records import Record

logger = get_logger(__name__)

#: What a reader of the events ``$2`` and later needs to know, unless the attempt has older events
#: and no log: a log that began in its middle would look whole. Always one row, without a span when
#: there is none.
_KNOWN_SQL = """
    SELECT j.runtime, s.*,
           (SELECT COALESCE(MAX(no), 0) FROM agent_spans WHERE attempt_id = $1) AS last_no
    FROM agent_attempts a
    JOIN agent_jobs j ON j.id = a.job_id
    LEFT JOIN agent_spans s ON s.attempt_id = a.id
         AND (s.no = 0 OR s.ended IS NULL OR s.facts->>'call_id' = ANY($3::text[])
              OR s.facts->>'response_id' = ANY($3::text[]) OR s.facts->>'block_id' = ANY($3::text[]))
    WHERE a.id = $1
      AND (EXISTS (SELECT FROM agent_records WHERE attempt_id = $1)
           OR NOT EXISTS (SELECT FROM agent_job_events WHERE attempt_id = $1 AND id < $2))
"""


async def record_events(
    conn: Any, attempt_id: int, events: Sequence[ReportedEvent], *, first_id: int
) -> None:
    """Add what ``events`` say to the attempt's log. ``first_id`` is the first one's id.

    The caller holds the attempt's row lock and has just stored them. An event that cannot be read
    is left out and logged: recording never fails a turn.
    """
    rows = await conn.fetch(_KNOWN_SQL, attempt_id, first_id, named_ids(events))
    if not rows:
        return
    spans = [span_of_row(row) for row in rows if row["no"] is not None]
    reader = EventReader(rows[0]["runtime"], spans, last_no=rows[0]["last_no"])
    records: list[Record] = []
    for event in events:
        try:
            records += reader.read(event)
        except Exception:
            logger.exception("Attempt %s has an event without a record", attempt_id)
    await append_records(conn, attempt_id, records)

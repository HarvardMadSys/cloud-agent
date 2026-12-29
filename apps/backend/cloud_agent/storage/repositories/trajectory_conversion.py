"""The trajectories of ended attempts that have none, made from what was stored of them.

Those are the attempts from before there were records, and the few whose log would have lacked
something (``cloud_agent.storage._sql.trajectory_events``). It goes when the events go.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.trajectory_events import EventReader
from cloud_agent.domain.trajectory_resources import MEMBER_WINDOW, resource_records
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.trajectory import append_records, read_spans
from cloud_agent.storage._sql.trajectory_events import forget_records, read_whole
from cloud_agent.storage.repositories.attempt_summaries import AttemptSettler
from cloud_agent_shared.trajectory.records import ATTEMPT, Note

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Events read at once.
_PAGE = 1_000

#: The window's ended attempts that have events, and no log or one that lacks the newest of them:
#: every event leaves a record that was not stored before it. Bounded by ids, so a pass costs the
#: same on any history.
_UNCONVERTED_SQL = """
    /* trajectory_conversion_unsettled */
    WITH recent AS (
        SELECT a.id, a.status
        FROM agent_attempts a
        WHERE $1::bigint IS NULL OR a.id < $1
        ORDER BY a.id DESC
        LIMIT $2
    )
    SELECT bounds.oldest, bounds.attempts, lacking.*
    FROM (SELECT MIN(id) AS oldest, COUNT(*) AS attempts FROM recent) bounds
    LEFT JOIN LATERAL (
        SELECT r.id AS attempt_id, event.seq AS event_seq
        FROM recent r
        CROSS JOIN LATERAL (
            SELECT seq, created_at FROM agent_job_events
            WHERE attempt_id = r.id ORDER BY seq DESC LIMIT 1
        ) event
        LEFT JOIN LATERAL (
            SELECT stored_at FROM agent_records
            WHERE attempt_id = r.id ORDER BY seq DESC LIMIT 1
        ) record ON TRUE
        WHERE r.status <> 'running'
          AND (record.stored_at IS NULL OR record.stored_at < event.created_at)
    ) lacking ON TRUE
    ORDER BY lacking.attempt_id DESC
"""

#: The attempt, if it is still over and nobody else holds it: another process may convert it.
_LOCK_SQL = """
    SELECT j.runtime
    FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id
    WHERE a.id = $1 AND a.status <> 'running'
    FOR UPDATE OF a SKIP LOCKED
"""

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


class PostgresTrajectoryConversion(AttemptSettler):
    """Makes the logs that ended attempts lack, each in one transaction."""

    _event = "agent_trajectory_conversion_failed"

    @override
    async def _unsettled(self, conn: Any, before: int | None, window: int) -> list[Any]:
        return list(await conn.fetch(_UNCONVERTED_SQL, before, window))

    @override
    async def _build(self, conn: Any, row: Any) -> None:
        attempt_id = int(row["attempt_id"])
        async with conn.transaction():
            runtime = await conn.fetchval(_LOCK_SQL, attempt_id)
            if runtime is None:
                return
            await forget_records(conn, attempt_id)
            await _convert_events(conn, attempt_id, runtime)
            await _convert_resources(conn, attempt_id)


async def _convert_events(conn: Any, attempt_id: int, runtime: str) -> None:
    reader, after = EventReader(runtime), 0
    while rows := await conn.fetch(_EVENTS_SQL, attempt_id, after, _PAGE):
        for row in rows:
            # Turns from before events had a time of their own have the time they were stored.
            at, known = row["occurred_at"], row["occurred_at"] is not None
            event = ReportedEvent(
                row["event_type"],
                load_json(row["payload"]),
                occurred_at=at if known else row["created_at"],
            )
            read_whole(reader, event, clock="read" if known else "stored")
        await append_records(conn, attempt_id, reader.take())
        after = rows[-1]["seq"]


async def _convert_resources(conn: Any, attempt_id: int) -> None:
    report = await conn.fetchrow(_REPORT_SQL, attempt_id)
    if report is None:
        return
    window = load_json(report["turn_summary"])
    if window:
        await append_records(conn, attempt_id, [Note(no=ATTEMPT, data={MEMBER_WINDOW: window})])
    spans = await read_spans(conn, attempt_id)
    records = resource_records(
        _said(report, "turn_summary", "turn_summary_seq", "turn_summary_received_at")
        | {
            "tool_calls": [_said(row) for row in await conn.fetch(_CALLS_SQL, attempt_id)],
            "processes": [_said(row) for row in await conn.fetch(_PROCESSES_SQL, attempt_id)],
        },
        (span for span in spans.values() if span.kind == "tool"),
        last_no=max(spans),
    )
    await append_records(conn, attempt_id, records)


def _said(row: Mapping[str, Any], *other: str) -> dict[str, Any]:
    """What a host reported, without the columns the control plane has beside it."""
    ours = {"attempt_id", "job_id", "created_at", *other}
    if not row.get("sample_count"):
        # The defaults of a report without samples, as every one is since sandboxes are shared.
        ours |= {"sample_count", "coverage", "overlap_n"}
    return {name: value for name, value in row.items() if name not in ours}

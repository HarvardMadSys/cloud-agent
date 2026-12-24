"""Reading every one of a job's usage events, as a full reduction of its usage takes them.

``job_usage_reads`` sums a job's usage from its attempts' thread-stats
rollups, each reduced only from the events it had not yet seen. A test holds
that to what the summaries give from all of the job's events, read here with
the same projection the rollups read them through.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.thread_stats import AttemptStatsAccumulator
from cloud_agent.storage._sql.ledger import USAGE_EVENT_PAYLOAD_SQL
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from cloud_agent.domain.thread_stats import AttemptStatsRollup

#: A minute in which test runs start and finish.
START = datetime(2026, 9, 9, 10, tzinfo=UTC)
END = START + timedelta(minutes=1)


async def job_usage_inputs(pool: Any, *, job_id: str) -> dict[str, Any]:
    """The runtime usage events of this job's attempts, without sibling turns."""
    async with pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
        attempts = await conn.fetch(
            "SELECT job_id, started_at FROM agent_attempts WHERE job_id = $1", job_id
        )
        events = await conn.fetch(
            f"""
            SELECT e.job_id, e.attempt_id, e.seq, e.event_type, e.created_at,
                   {USAGE_EVENT_PAYLOAD_SQL} AS payload
            FROM agent_job_events e
            WHERE e.job_id = $1
            ORDER BY e.attempt_id, e.seq
            """,
            job_id,
        )
    return {
        "job_ids": [job_id],
        "attempts": [dict(row) for row in attempts],
        "events": [{**dict(row), "payload": load_json(row["payload"])} for row in events],
    }


def rollups_from_events(events: Iterable[Mapping[str, Any]]) -> list[AttemptStatsRollup]:
    """Each attempt's rollup reduced from its events, as the store's usage read returns them."""
    by_attempt: dict[tuple[str, int], list[Mapping[str, Any]]] = {}
    for event in events:
        by_attempt.setdefault((str(event["job_id"]), int(event["attempt_id"])), []).append(event)
    rollups = []
    for (job_id, attempt_id), attempt_events in by_attempt.items():
        accumulator = AttemptStatsAccumulator(attempt_id=attempt_id, job_id=job_id)
        accumulator.extend(sorted(attempt_events, key=lambda event: int(event["seq"])))
        rollups.append(accumulator.finish())
    return rollups


def attempt_row(
    job_id: str, attempt_id: int, *reports: Mapping[str, int | None], attempt_no: int = 1
) -> dict[str, Any]:
    """An attempt as the usage reads return it, reduced from one report per model call."""
    rollups = rollups_from_events(
        {
            "job_id": job_id,
            "attempt_id": attempt_id,
            "seq": seq,
            "event_type": "usage",
            "payload": report,
        }
        for seq, report in enumerate(reports, 1)
    )
    return {
        "job_id": job_id,
        "attempt_id": attempt_id,
        "attempt_no": attempt_no,
        "rollup": rollups[0] if rollups else None,
    }

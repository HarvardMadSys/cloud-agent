"""Attempts seeded straight into the ledger, for the usage and residency tests.

:func:`seed_attempt` writes one attempt of a job, a new job when none is
given, started and finished when the test says.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from tests.support.agent_jobs import create_job as _create_job

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


async def seed_attempt(
    db,
    store: Storage,
    *,
    job: dict | None = None,
    attempt_no: int = 1,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
) -> tuple[dict, int]:
    """Seed an attempt of ``job`` (a new job when none is given)."""
    job = await _create_job(store) if job is None else job
    started_at = started_at or datetime.now(UTC) - timedelta(seconds=10)
    async with db.acquire() as conn:
        attempt_id = await conn.fetchval(
            """
            INSERT INTO agent_attempts (
                job_id, thread_id, attempt_no, lease_owner, lease_generation,
                lease_expires_at, started_at, finished_at, status
            ) VALUES ($1, $6, $2, 'ledger-test', $2::integer, NOW() + INTERVAL '1 hour', $3, $4, $5)
            RETURNING id
            """,
            job["id"],
            attempt_no,
            started_at,
            finished_at,
            "running" if finished_at is None else "finished",
            job["thread_id"],
        )
    return job, attempt_id

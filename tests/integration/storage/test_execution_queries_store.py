"""Execution reads, against a real database."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.attempt_ledger import seed_attempt

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


async def test_a_job_is_shown_with_the_times_of_its_newest_attempt(
    job_pool, job_store: Storage
) -> None:
    job = await create_job(job_store)
    # The later attempt has the lower id, so only its number can put it first.
    _, second = await seed_attempt(job_pool, job_store, job=job, attempt_no=2, started_at=NOON)
    await seed_attempt(job_pool, job_store, job=job, finished_at=NOON)
    another, _ = await seed_attempt(job_pool, job_store, attempt_no=3)
    await job_pool.execute(
        "UPDATE agent_attempts SET continuity_mode = 'hot', context_status = 'live' WHERE id = $1",
        second,
    )
    queries = job_store.execution_queries

    assert await queries.newest_attempt(job_id=job["id"]) == {
        "attempt_id": second,
        "continuity_mode": "hot",
        "context_status": "live",
        "started_at": NOON,
        "finished_at": None,
    }
    assert (await queries.newest_attempt(job_id=another["id"]))["started_at"] is not None


async def test_a_job_that_has_not_run_has_no_attempt(job_store: Storage) -> None:
    job = await create_job(job_store)
    assert await job_store.execution_queries.newest_attempt(job_id=job["id"]) is None

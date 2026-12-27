"""The restore point of the files a turn began with, as the turn's admission records it."""

from __future__ import annotations

import pytest
from tests.integration.storage.test_unadmitted_turn_sandbox import _fence, _first_turn
from tests.support.session_forks import forked, materialized

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

POINT, LATER = "0123456789abcdef", "fedcba9876543210"


async def _admit(store, job, claim, sandbox, point=None, reason=None, **changed) -> bool:
    fence = _fence(job, claim, sandbox) | {
        "residency_generation": sandbox["residency_generation"],
        "job_id": job["id"],
        **changed,
    }
    return await store.sandbox.admit_thread_sandbox_turn(
        **fence, files_point=point, files_point_reason=reason
    )


async def _recorded(store, job):
    read = await store.conversation_queries.get_job(job["id"])
    return read["files_point"], read["files_point_reason"], read["revision"]


@pytest.mark.parametrize("first", [(POINT, None), (None, "timed_out")])
async def test_what_a_turns_first_admission_records_stays(job_store, first):
    """A later attempt's point already holds what the first attempt changed."""
    job, claim, sandbox = await _first_turn(job_store)
    # Where points are off, an admission says nothing.
    assert await _admit(job_store, job, claim, sandbox)
    assert (await _recorded(job_store, job))[:2] == (None, None)
    for later in (first, (LATER, None), (None, "failed"), (None, None)):
        assert await _admit(job_store, job, claim, sandbox, *later)
        assert (await _recorded(job_store, job))[:2] == first


async def test_a_page_learns_of_the_point(job_store):
    job, claim, sandbox = await _first_turn(job_store)
    _, _, before = await _recorded(job_store, job)
    assert await _admit(job_store, job, claim, sandbox, POINT)
    _, _, after = await _recorded(job_store, job)
    assert after > before


async def test_a_refused_admission_records_nothing(job_store):
    job, claim, sandbox = await _first_turn(job_store)
    generation = sandbox["residency_generation"] + 1
    assert not await _admit(job_store, job, claim, sandbox, POINT, residency_generation=generation)
    assert (await _recorded(job_store, job))[:2] == (None, None)


async def test_a_forks_copies_keep_the_points_of_the_files_it_shares(
    job_pool, job_store, monkeypatch
):
    operation, job = await forked(job_store, monkeypatch, target_sorts_first=False)
    await materialized(job_store, operation)
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET files_point = $2 WHERE id = $1", job["id"], POINT)
    assert await job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
    async with job_pool.acquire() as conn:
        copied = await conn.fetchval(
            "SELECT files_point FROM agent_jobs WHERE thread_id = $1",
            operation["target_thread_id"],
        )
    assert copied == POINT

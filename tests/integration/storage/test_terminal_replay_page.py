"""Real PostgreSQL replay cursors and canonical host/manifest projections."""

import pytest
from tests.support.agent_jobs import (
    create_job as _create_job,
    reserve_retained_chat as _reserve_retained_chat,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_tied_timestamps_page_past_failed_prefix_even_after_cursor_is_cleared(
    job_pool, job_store
):
    jobs = [await _create_job(job_store) for _ in range(101)]
    ids = sorted(job["id"] for job in jobs)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'cancelled', terminal_resume_pending = TRUE, "
            "updated_at = '2026-01-01T00:00:00Z' WHERE id = ANY($1::text[])",
            ids,
        )
    page = await job_store.sandbox.terminal_resume_page()
    assert [row["id"] for row in page] == ids[:100]
    assert all(row["thread_sandbox"] is None for row in page)
    cursor = (page[-1]["updated_at"], page[-1]["id"])
    assert await job_store.sandbox.mark_terminal_resume_complete(job_id=cursor[1])
    tail = await job_store.sandbox.terminal_resume_page(after=cursor)
    assert [row["id"] for row in tail] == ids[100:]
    assert (
        await job_store.sandbox.terminal_resume_page(after=(tail[0]["updated_at"], tail[0]["id"]))
        == []
    )


async def test_replay_reads_same_current_owner_and_manifest_without_job_payload(
    job_pool, job_store
):
    job, claim, sandbox = await _reserve_retained_chat(job_store)
    await job_store.host_pool.register_host(host="moved-host", credential_hash="new-host-hash")
    await job_store.host_pool.record_host_heartbeat(
        host="moved-host", sandbox_manager_url="http://moved-host:9101"
    )
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() WHERE id = $1",
            claim["attempt_id"],
        )
        await conn.execute(
            "UPDATE agent_jobs SET state = 'failed', terminal_resume_pending = TRUE WHERE id = $1",
            job["id"],
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET host = 'moved-host' WHERE id = $1", sandbox["sandbox_id"]
        )
    [row] = await job_store.sandbox.terminal_resume_page()
    full = await job_store.conversation_queries.get_job(job["id"])
    owner = await job_store.host_pool.host_for_job(job_id=job["id"])
    assert row["thread_sandbox"] == full["thread_sandbox"]
    assert row["host"] == owner["host"] == "moved-host"
    assert row["sandbox_manager_url"] == owner["sandbox_manager_url"] == "http://moved-host:9101"
    assert set(row) == {
        "id",
        "thread_id",
        "updated_at",
        "thread_sandbox",
        "host",
        "sandbox_manager_url",
    }
    # A marked row that has become nonterminal cannot be replayed or cleared.
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'queued' WHERE id = $1", job["id"])
    assert await job_store.sandbox.terminal_resume_page() == []
    assert not await job_store.sandbox.mark_terminal_resume_complete(job_id=job["id"])


@pytest.mark.parametrize("left", [False, True])
async def test_a_turn_that_ended_without_its_terminals_is_replayed(job_pool, job_store, left: bool):
    job, claim, _sandbox = await _reserve_retained_chat(job_store)

    assert await job_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="failed",
        terminals_left=left,
    )

    page = await job_store.sandbox.terminal_resume_page()
    assert [row["id"] for row in page] == ([job["id"]] if left else [])
    assert await job_store.sandbox.mark_terminal_resume_complete(job_id=job["id"]) is left

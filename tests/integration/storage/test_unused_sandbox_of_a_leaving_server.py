"""A server moves out or is removed after it gave back a new chat's first message.

It has said that nothing there uses the chat's sandbox.
"""

from __future__ import annotations

import pytest
from tests.integration.storage.test_host_move_out_store import _moving_out
from tests.integration.storage.test_interrupted_runs import IDLE_TIMEOUT_S
from tests.support import sandbox_restores as restores
from tests.support.agent_jobs import create_job

from cloud_agent.workers.sandbox_move_out import move_out_sandboxes

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _given_back(pool, store) -> dict:
    """Runner A reserved the sandbox and gave the message back: its manager was restarting."""
    await restores.enable_archives(store)
    await restores.enrol_host(store, "runner-a", restores.ARCHIVE_HOST)
    job = await create_job(store)
    claim = await restores.claim_on_host(store, "runner-a", restores.ARCHIVE_HOST)
    sandbox = await restores.reserve(store, job, claim, "runner-a")
    await store.sandbox.abandon_thread_sandbox(
        **restores.sandbox_fence(job, claim, sandbox),
        lost=False,
        detail="the sandbox manager is restarting",
        idle_timeout_seconds=IDLE_TIMEOUT_S,
    )
    assert await store.sandbox.forget_unused_sandbox(
        **restores.sandbox_fence(job, claim, sandbox), sandbox_id=sandbox["sandbox_id"]
    )
    assert await store.attempt_commands.release_claim(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="sandbox_manager_unavailable",
        retry_after_seconds=0,
    )
    await restores.enrol_host(store, "runner-c", restores.RESTORE_HOST)
    return job


async def _is_taken(pool, store) -> None:
    claims = [
        await restores.claim_on_host(store, host, restores.RESTORE_HOST)
        for host in ("runner-a", "runner-c")
    ]
    assert any(claims), f"no server takes the message: {await restores.state(pool)}"


async def test_it_runs_while_its_server_is_moving_out(job_pool, job_store):
    await _given_back(job_pool, job_store)
    await _moving_out(job_pool)
    await move_out_sandboxes(job_store)
    await _is_taken(job_pool, job_store)


async def test_its_server_can_be_removed(job_pool, job_store):
    await _given_back(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a") in {"ok", "moving_out"}


async def test_it_runs_after_its_server_was_removed(job_pool, job_store):
    await _given_back(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '2 days'")
    await job_store.attempt_commands.sweep_queued_follow_ups()
    await _is_taken(job_pool, job_store)

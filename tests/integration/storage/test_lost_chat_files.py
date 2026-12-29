"""What the owner of a chat whose agent session is lost may still do with its files."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import expire_attempt, reserve_shared_chat

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_the_files_of_a_chat_that_lost_its_session_stay_its_owners(
    job_pool, job_store: Storage
):
    """Once the lost run's sandbox has stopped, saves and restores go on; a terminal does not."""
    job, claim, sandbox = await reserve_shared_chat(job_store)
    assert await job_store.sandbox.mark_thread_sandbox_running(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        sandbox_generation=sandbox["generation"],
        activation_generation=sandbox["activation_generation"],
        container_id="container-lost",
        context_status="new",
    )
    files_ready = partial(job_store.sandbox.thread_files_ready, thread_id=job["thread_id"])
    await expire_attempt(job_pool, job_store, claim["attempt_id"])
    assert await files_ready() is False
    await job_store.attempt_commands.reap_expired()
    member = await job_pool.fetchrow(
        "SELECT m.context_status, g.state FROM agent_thread_sandbox_memberships m "
        "JOIN agent_sandboxes g ON g.id = m.sandbox_id WHERE m.thread_id = $1",
        job["thread_id"],
    )
    assert tuple(member) == ("lost", "stopping")
    assert await files_ready() is False

    async def group_is(state: str) -> None:
        await job_pool.execute(
            "UPDATE agent_sandboxes SET state = $2, stop_requested_at = NULL WHERE id = $1",
            sandbox["sandbox_id"],
            state,
        )

    await group_is("stopped")
    assert await files_ready() is True
    assert await job_store.sandbox.thread_workspace_ready(thread_id=job["thread_id"]) is False
    await group_is("lost")
    assert await files_ready() is False

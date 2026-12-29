"""A new chat whose server could not give it a sandbox starts on another one."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    RESTORE_HOST,
    claim_on_host,
    enable_archives,
    enrol_host,
    reserve,
    sandbox_fence,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_FULL, _FREE = "runner-a", "runner-b"


async def _first_turn(store: Storage) -> tuple[Any, Any, Any]:
    await enable_archives(store)
    await enrol_host(store, _FULL, RESTORE_HOST)
    await enrol_host(store, _FREE, RESTORE_HOST)
    job = await create_job(store, task_prompt="a new chat")
    claim = await claim_on_host(store, _FULL, RESTORE_HOST)
    assert claim is not None
    return job, claim, await reserve(store, job, claim, _FULL)


async def _abandon(store: Storage, job: Any, claim: Any, sandbox: Any, **said: Any) -> Any:
    options = {"lost": False, "sandbox_discarded": True, "detail": "no sandbox", **said}
    return await store.sandbox.abandon_thread_sandbox(
        **sandbox_fence(job, claim, sandbox), idle_timeout_seconds=1800, **options
    )


async def _end(store: Storage, claim: Any, state: str = "failed") -> None:
    assert await store.attempt_commands.transition(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state=state,
        detail="no sandbox",
    )


@pytest.mark.parametrize("adopted", [False, True])
async def test_the_next_message_starts_on_another_server(
    job_pool, job_store: Storage, adopted: bool
):
    job, claim, sandbox = await _first_turn(job_store)
    if adopted:
        # The server's report named a container that it has since removed.
        await job_pool.execute("UPDATE agent_sandboxes SET container_id = 'c'")

    left = await _abandon(job_store, job, claim, sandbox)

    assert (left["sandbox_id"], left["host"]) == (sandbox["sandbox_id"], _FULL)
    assert await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"]) is None
    assert await job_pool.fetchval("SELECT count(*) FROM agent_sandboxes") == 0
    await _end(job_store, claim)
    again = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="try again"
    )
    elsewhere = await claim_on_host(job_store, _FREE, RESTORE_HOST)
    assert elsewhere is not None
    assert elsewhere["id"] == again["id"]
    assert (await reserve(job_store, again, elsewhere, _FREE))["host"] == _FREE


async def test_a_first_message_handed_back_starts_on_another_server(job_store: Storage):
    job, claim, sandbox = await _first_turn(job_store)
    await _abandon(job_store, job, claim, sandbox)
    assert await job_store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        retry_after_seconds=0,
    )

    elsewhere = await claim_on_host(job_store, _FREE, RESTORE_HOST)

    assert elsewhere is not None
    assert elsewhere["id"] == job["id"]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (None, {"sandbox_discarded": False}),
        (None, {"lost": True}),
        ("UPDATE agent_sandboxes SET active_operation_count = 1", {}),
        ("UPDATE agent_sandboxes SET stop_requested_at = now()", {}),
        ("UPDATE agent_sandboxes SET deletion_state = 'pending'", {}),
        ("UPDATE agent_thread_sandbox_memberships SET last_settled_job_id = $1", {}),
        ("UPDATE agent_thread_sandbox_memberships SET residency_generation = 1", {}),
        # What refers to the sandbox and may not go with it.
        (
            "INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source) "
            "SELECT id, 1, 'something', 'host' FROM agent_sandboxes",
            {},
        ),
    ],
)
async def test_a_sandbox_with_anything_on_record_stays(
    job_pool, job_store: Storage, change: str | None, said: dict[str, Any]
):
    job, claim, sandbox = await _first_turn(job_store)
    if change is not None:
        await job_pool.execute(change, *([job["id"]] if "$1" in change else []))

    assert await _abandon(job_store, job, claim, sandbox, **said) is not None

    kept = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert kept is not None
    assert (kept["sandbox_id"], kept["host"]) == (sandbox["sandbox_id"], _FULL)

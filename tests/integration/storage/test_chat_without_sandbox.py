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

from cloud_agent.storage._sql.sandbox_transitions import FORGET_UNUSED_MEMBER_SQL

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


async def _release(store: Storage, job: Any, claim: Any, sandbox: Any, *, lost: bool) -> None:
    left = await store.sandbox.abandon_thread_sandbox(
        **sandbox_fence(job, claim, sandbox),
        lost=lost,
        detail="no sandbox",
        idle_timeout_seconds=1800,
    )
    assert left is not None


async def _forget(store: Storage, job: Any, claim: Any, sandbox: Any, **other: Any) -> bool | None:
    fence = {**sandbox_fence(job, claim, sandbox), "sandbox_id": sandbox["sandbox_id"], **other}
    return await store.sandbox.forget_unused_sandbox(**fence)


async def _leave(store: Storage, job: Any, claim: Any, sandbox: Any) -> bool | None:
    await _release(store, job, claim, sandbox, lost=False)
    return await _forget(store, job, claim, sandbox)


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
        # The server's report named the container that did not start.
        await job_pool.execute("UPDATE agent_sandboxes SET container_id = 'c'")

    assert await _leave(job_store, job, claim, sandbox) is True

    # The answer may get lost.
    assert await _forget(job_store, job, claim, sandbox) is True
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
    assert await _leave(job_store, job, claim, sandbox)
    assert await job_store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        retry_after_seconds=0,
    )

    elsewhere = await claim_on_host(job_store, _FREE, RESTORE_HOST)

    assert elsewhere is not None
    assert elsewhere["id"] == job["id"]


async def test_only_the_turn_that_has_the_message_can_free_the_chat(job_store: Storage):
    job, claim, sandbox = await _first_turn(job_store)
    # Before its release the turn still has the sandbox.
    assert await _forget(job_store, job, claim, sandbox) is False
    await _release(job_store, job, claim, sandbox, lost=False)
    assert await _forget(job_store, job, claim, sandbox, activation_generation=2) is False
    assert await _forget(job_store, job, claim, sandbox, sandbox_generation=2) is False
    assert await _forget(job_store, job, claim, sandbox, sandbox_id="asbx_other") is False
    await _end(job_store, claim)

    assert await _forget(job_store, job, claim, sandbox) is None

    assert await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"]) is not None


@pytest.mark.parametrize(
    ("change", "lost"),
    [
        ("", True),
        ("UPDATE agent_sandboxes SET active_operation_count = 1", False),
        ("UPDATE agent_sandboxes SET stop_requested_at = now()", False),
        ("UPDATE agent_sandboxes SET deletion_state = 'pending'", False),
        # The owner opened the files or a terminal meanwhile, and may have left something.
        ("UPDATE agent_sandboxes SET start_seq = start_seq + 1", False),
        ("UPDATE agent_thread_sandbox_memberships SET last_settled_job_id = $1", False),
        ("UPDATE agent_thread_sandbox_memberships SET residency_generation = 1", False),
        # What refers to the sandbox and may not go with it.
        (
            "INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source) "
            "SELECT id, 1, 'something', 'host' FROM agent_sandboxes",
            False,
        ),
        (
            "INSERT INTO agent_sandbox_usage_days (sandbox_id, user_id, day) "
            "SELECT id, user_id, current_date FROM agent_sandboxes",
            False,
        ),
    ],
)
async def test_a_sandbox_with_anything_on_record_stays(
    job_pool, job_store: Storage, change: str, lost: bool
):
    job, claim, sandbox = await _first_turn(job_store)
    await job_pool.execute("UPDATE agent_sandboxes SET container_id = 'c'")
    if change:
        await job_pool.execute(change, *([job["id"]] if "$1" in change else []))
    await _release(job_store, job, claim, sandbox, lost=lost)

    assert await _forget(job_store, job, claim, sandbox) is False

    # Its server is told so and keeps the container that the record names.
    kept = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert kept is not None
    assert (kept["sandbox_id"], kept["host"]) == (sandbox["sandbox_id"], _FULL)
    assert kept["container_id"] == "c"


async def test_nothing_goes_with_a_sandbox_unseen(job_pool):
    """The deletion of a sandbox deletes the rows of these tables too, without a refusal."""
    tables = await job_pool.fetch(
        "SELECT DISTINCT conrelid::regclass::text AS name FROM pg_constraint "
        "WHERE confrelid = 'agent_sandboxes'::regclass AND contype = 'f' AND confdeltype <> 'r' "
        "AND confdeltype <> 'a'"
    )
    # Nothing writes the last of them any more.
    unseen = {row["name"] for row in tables if row["name"] not in FORGET_UNUSED_MEMBER_SQL}
    assert unseen == {"agent_model_connection_scan_keys"}


async def test_a_turn_can_tell_that_another_asked_for_the_sandbox_before(job_store: Storage):
    """Then the server may still be making it, though it did not begin with this turn's request."""
    job, claim, sandbox = await _first_turn(job_store)
    assert sandbox["activation_generation"] == 1
    await _release(job_store, job, claim, sandbox, lost=False)
    assert await job_store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        retry_after_seconds=0,
    )
    again = await claim_on_host(job_store, _FULL, RESTORE_HOST)
    assert again is not None

    assert (await reserve(job_store, job, again, _FULL))["activation_generation"] == 2

"""A turn that waits for its owner's sign-in reads so in every list, and its tabs hear of it."""

from __future__ import annotations

import asyncio
import json

import pytest
from tests.integration.storage.test_event_batches import _claimed, _listen
from tests.support.agent_jobs import claim_job, create_job, expire_attempt

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.ports.change_wakes import OWNER_CHANGES_CHANNEL

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_WAITING = {"phase": "subscription_sign_in_waiting", "runtime": "codex", "expires_at": "x"}
_SIGNED_IN = {"phase": "subscription_signed_in", "runtime": "codex"}


async def _append(store, fence: dict, *payloads: dict, first_seq: int = 1) -> None:
    events = [
        ReportedEvent("lifecycle", payload, seq) for seq, payload in enumerate(payloads, first_seq)
    ]
    assert await store.attempt_commands.append_events(**fence, events=events) is not None


async def _read(store, job: dict) -> tuple[bool, bool, bool, int]:
    """What the turn's page, a list and a push say, and the turn's revision."""
    page = await store.conversation_queries.get_job(job["id"])
    listed = await store.conversation_queries.list_jobs(user_id=job["user_id"])
    pushed = await store.conversation_queries.owner_changes(
        user_id=job["user_id"], job_ids=[job["id"]], thread_ids=[]
    )
    (row,) = [entry for entry in listed if entry["id"] == job["id"]]
    (push,) = pushed["jobs"]
    assert page["revision"] == push["revision"]
    return (
        page["waiting_for_sign_in"],
        row["waiting_for_sign_in"],
        push["waiting_for_sign_in"],
        push["revision"],
    )


async def test_the_wait_is_read_everywhere_and_ends_with_the_sign_in(job_store):
    job, fence = await _claimed(job_store)
    *before, first = await _read(job_store, job)
    assert before == [False] * 3

    await _append(job_store, fence, _WAITING)
    *waiting, second = await _read(job_store, job)
    assert waiting == [True] * 3
    assert second > first, "a tab takes a push only with a new revision"

    # Another event during the wait, such as a message sent into the turn, does not end it.
    await job_store.attempt_commands.append_events(
        **fence, events=[ReportedEvent("lifecycle", {"phase": "sandbox_incident"}, 2)]
    )
    assert (await _read(job_store, job))[:3] == (True, True, True)

    await _append(job_store, fence, _SIGNED_IN, first_seq=3)
    *after, third = await _read(job_store, job)
    assert after == [False] * 3
    assert third > second


async def test_a_repeated_event_moves_nothing_again(job_store):
    job, fence = await _claimed(job_store)
    await _append(job_store, fence, _WAITING)
    revision = (await _read(job_store, job))[3]
    await _append(job_store, fence, _WAITING)
    assert (await _read(job_store, job))[3] == revision


async def test_a_late_copy_of_the_wait_does_not_undo_the_sign_in(job_store):
    """A host sends a batch again when its answer is lost, and the copy may arrive last."""
    job, fence = await _claimed(job_store)
    await _append(job_store, fence, _WAITING)
    await _append(job_store, fence, _SIGNED_IN, first_seq=2)
    signed_in = await _read(job_store, job)
    assert signed_in[:3] == (False, False, False)

    await _append(job_store, fence, _WAITING)

    assert await _read(job_store, job) == signed_in


async def test_the_owners_tabs_hear_of_it(job_store, job_pool):
    job, fence = await _claimed(job_store)
    heard = await _listen(OWNER_CHANGES_CHANNEL)
    try:
        await _append(job_store, fence, _WAITING)
        payloads = [json.loads(payload) for payload in await heard.until_quiet(job_pool)]
    finally:
        await heard.connection.close()
    assert {"user": job["user_id"], "kind": "job", "id": job["id"]} in payloads


async def test_a_turn_that_ended_or_went_back_to_the_queue_waits_no_more(job_store, job_pool):
    job, fence = await _claimed(job_store)
    await _append(job_store, fence, _WAITING)
    await expire_attempt(job_pool, job_store, fence["attempt_id"])
    await job_store.attempt_commands.reap_expired()
    assert (await _read(job_store, job))[:3] == (False, False, False)
    again = await claim_job(job_store, worker_id="w2", lease_ttl_seconds=60)
    assert again is not None and again["id"] == job["id"]
    assert again["attempt_id"] != fence["attempt_id"]
    assert (await _read(job_store, job))[:3] == (False, False, False)


async def test_the_wait_takes_its_locks_in_a_stops_order(job_store, job_pool):
    """A Stop locks the conversation, then the turn; the other order would deadlock with it."""
    job, fence = await _claimed(job_store)
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", job["thread_id"]
        )
        append = asyncio.create_task(_append(job_store, fence, _WAITING))
        await asyncio.sleep(0.3)
        assert not append.done()
        # Shorter than the deadlock check, whose victim is retried and would hide it.
        await conn.execute("SET LOCAL lock_timeout = '500ms'")
        await conn.execute("UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", job["id"])
    await asyncio.wait_for(append, 30)
    read = await job_store.conversation_queries.get_job(job["id"])
    assert read["cancel_requested"] and read["waiting_for_sign_in"]


async def test_a_new_turn_does_not_wait(job_store):
    job = await create_job(job_store)
    assert (await job_store.conversation_queries.get_job(job["id"]))["waiting_for_sign_in"] is False

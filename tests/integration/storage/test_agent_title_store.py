"""Real PostgreSQL behaviour of a conversation named after its agent's name for it.

The name replaces only the title taken from the prompt (``fallback``), is heard
only from the attempt holding the live lease of the conversation's first turn,
and is stored as ``generated``. An owner's rename, a fork's inherited title
and an earlier agent name are kept.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import claim_job, create_job, expire_attempt
from tests.support.follow_ups import append_follow_up

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_NAME = "Rattle language examples"


async def _running_first_turn(store: Storage) -> tuple[dict, dict]:
    job = await create_job(store, task_prompt="can you write me some rattle examples?")
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    return job, claim


async def _adopt(store: Storage, claim: dict, title: str = _NAME) -> bool:
    return await store.conversation_commands.adopt_agent_title(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        title=title,
    )


async def _title(store: Storage, job_id: str) -> tuple[str, str]:
    job = await store.conversation_queries.get_job(job_id)
    assert job is not None
    return job["title"], job["title_source"]


async def test_the_first_turns_live_attempt_names_the_conversation_once(job_store: Storage):
    job, claim = await _running_first_turn(job_store)
    assert await _title(job_store, job["id"]) == (job["title"], "fallback")

    assert await _adopt(job_store, claim) is True
    assert await _title(job_store, job["id"]) == (_NAME, "generated")

    # The agent naming its session again does not rename the conversation.
    assert await _adopt(job_store, claim, "Rattle examples in French") is False
    assert await _title(job_store, job["id"]) == (_NAME, "generated")


async def test_an_owners_rename_is_kept(job_store: Storage):
    job, claim = await _running_first_turn(job_store)
    assert await job_store.conversation_commands.set_thread_title(
        job_id=job["id"], user_id=job["user_id"], title="My rattle notes"
    )

    assert await _adopt(job_store, claim) is False
    assert await _title(job_store, job["id"]) == ("My rattle notes", "manual")


@pytest.mark.parametrize("source", ["inherited", "generated"])
async def test_a_title_that_is_not_the_prompts_is_kept(job_pool, job_store: Storage, source):
    """A fork's inherited title, and one an agent already gave."""
    job, claim = await _running_first_turn(job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET title = 'Kept title', title_source = $2 WHERE id = $1",
            job["thread_id"],
            source,
        )

    assert await _adopt(job_store, claim) is False
    assert await _title(job_store, job["id"]) == ("Kept title", source)


async def test_only_the_attempt_holding_the_live_lease_is_heard(job_pool, job_store: Storage):
    job, claim = await _running_first_turn(job_store)
    stale = {**claim, "lease_generation": claim["lease_generation"] + 1}
    assert await _adopt(job_store, stale) is False
    assert await _adopt(job_store, {**claim, "attempt_id": claim["attempt_id"] + 1000}) is False
    other = await create_job(job_store, task_prompt="another conversation")
    assert await _adopt(job_store, {**claim, "id": other["id"]}) is False

    await expire_attempt(job_pool, job_store, claim["attempt_id"])
    assert await _adopt(job_store, claim) is False
    assert await _title(job_store, job["id"]) == (job["title"], "fallback")
    assert await _title(job_store, other["id"]) == (other["title"], "fallback")


async def test_a_later_turn_does_not_name_the_conversation(job_pool, job_store: Storage):
    """Only the first turn's agent names it, even while the title is still the prompt's."""
    parent, claim = await _running_first_turn(job_store)
    child = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id="user-1", prompt="and now in French"
    )
    assert child is not None and child["state"] == "queued"
    assert (
        await job_store.attempt_commands.request_cancel(job_id=parent["id"], user_id="user-1")
        == "running"
    )
    assert await job_store.attempt_commands.release_claim(
        job_id=parent["id"], attempt_id=claim["attempt_id"]
    )
    child_claim = await claim_job(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert child_claim is not None and child_claim["id"] == child["id"]

    assert await _adopt(job_store, child_claim) is False
    assert await _title(job_store, child["id"]) == (parent["title"], "fallback")

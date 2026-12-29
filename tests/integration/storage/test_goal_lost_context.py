"""A chat whose queued turn fails with its sandbox pauses its goal, which says what was lost.

A round that fails in the queue asks for no other. Its goal stayed active with nothing to run,
until the stall sweep paused it as a scheduling failure and asked its owner to resume it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.integration.storage.test_host_move_out_store import _on_machine, _silent
from tests.support.agent_jobs import expire_attempt, reserve_retained_chat
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.support.sandbox_restores import (
    RESTORE_HOST,
    age_restore_failure,
    claim_on_host,
    covered,
    enrol_host,
    reserve,
    sandbox_fence,
    settled_stopped_group,
    state,
)

from cloud_agent.schemas.goals import GoalInput
from cloud_agent_shared.sandbox_restore import (
    INVALID_REPORTS_OF_ONE_HOST,
    RESTORE_RETRY_DELAYS_S,
)

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_EARLIER_TURN = "an earlier turn lost the retained sandbox context"
_DELETED = "an administrator deleted this conversation's sandbox"
_NOT_RESTORED = "the sandbox could not be restored"
_RECLAIMED = "the server holding this conversation's sandbox was reclaimed by its provider"


async def _set_goal(store: Storage, job: dict[str, Any]) -> dict[str, Any]:
    goal = await store.goals.set_goal(
        thread_id=job["thread_id"], user_id=job["user_id"], goal=GoalInput(objective="ship it")
    )
    assert goal is not None
    return goal


async def _queued_round(store: Storage, job: dict[str, Any]) -> dict[str, Any]:
    """The first automatic round of a new goal, which waits for a host."""
    goal = await _set_goal(store, job)
    async with store.goal_wakeups.transaction() as conn:
        queued = await store.conversation_commands.create_goal_round(
            conn=conn,
            thread_id=job["thread_id"],
            goal_id=goal["goal_id"],
            revision=goal["revision"],
            round_number=1,
            prompt='<goal_round kind="work" round="1">',
            client_request_id=f"goal:{job['thread_id']}:{goal['goal_id']}:work:1",
            client_request_fingerprint="goal-round:work:1",
        )
    assert queued is not None and queued["state"] == "queued"
    return queued


async def _queued_message(pool: Any, store: Storage, job: dict[str, Any]) -> dict[str, Any]:
    """A message behind the turn of a chat that has a goal."""
    await _set_goal(store, job)
    queued = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="then this"
    )
    assert queued is not None and queued["state"] == "queued"
    return queued


async def _assert_both_say(store: Storage, queued: dict[str, Any], cause: str) -> None:
    turn = await store.conversation_queries.get_job(queued["id"])
    assert turn is not None
    assert (turn["state"], turn["detail"]) == ("failed", f"not run because {cause}")
    goal = await store.goals.get_goal(thread_id=queued["thread_id"])
    assert goal is not None
    assert (goal["state"], goal["pause_reason"], goal["pause_detail"]) == (
        "paused",
        "context_lost",
        f"no round can run because {cause}",
    )


async def test_a_server_its_provider_reclaimed(job_pool, job_store: Storage):
    job, group = await settled_stopped_group(job_pool, job_store)
    queued = await _queued_round(job_store, job)
    await _on_machine(job_pool, "ended", observed_state="terminated")
    await _silent(job_pool)

    assert await job_store.compute_resources.lose_reclaimed_groups(
        allocation_id="ended", quiet_seconds=600
    ) == [group["sandbox_id"]]

    await _assert_both_say(job_store, queued, _RECLAIMED)


async def test_a_sandbox_deleted_while_it_waited_in_its_checkpoint(job_pool, job_store: Storage):
    job, group = await covered(job_pool, job_store)
    queued = await _queued_round(job_store, job)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"

    assert await request_delete(job_store, group["sandbox_id"], discard=True) == "accepted"

    await _assert_both_say(job_store, queued, _DELETED)


@pytest.mark.parametrize("discard", [True, False])
async def test_a_sandbox_the_deletion_worker_removed(job_pool, job_store: Storage, discard: bool):
    job, group = await settled_stopped_group(job_pool, job_store)
    queued = await _queued_round(job_store, job)
    assert await request_delete(job_store, group["sandbox_id"], discard=discard) == "accepted"
    claim = await job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    fence = worker_fence(claim)

    if discard:
        assert await job_store.sandbox.complete_admin_sandbox_discard(**fence)
    else:
        assert await job_store.sandbox.record_admin_sandbox_archive(
            **fence, archive_key="s3://archives/one.tar", sha256="a" * 64, size_bytes=4096
        )
        assert await job_store.sandbox.complete_admin_sandbox_deletion(**fence)

    await _assert_both_say(job_store, queued, _DELETED)


@pytest.mark.parametrize("ending", ["transition", "reaper", "abandon"])
async def test_a_turn_that_lost_the_context_before_a_queued_one(
    job_pool, job_store: Storage, ending: str
):
    job, claim, sandbox = await reserve_retained_chat(job_store)
    fence = sandbox_fence(job, claim, sandbox)
    if ending != "abandon":
        assert await job_store.sandbox.mark_thread_sandbox_running(
            **fence, container_id="container-one", context_status="new"
        )
        assert await job_store.sandbox.admit_thread_sandbox_turn(
            **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
        )
    queued = await _queued_message(job_pool, job_store, job)

    if ending == "transition":
        assert await job_store.attempt_commands.transition(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            from_states=("running",),
            to_state="failed",
            detail="the agent exited",
        )
    elif ending == "reaper":
        await expire_attempt(job_pool, job_store, claim["attempt_id"])
        actions = await job_store.attempt_commands.reap_expired(max_attempts=3)
        assert [action["action"] for action in actions] == ["failed"]
    else:
        left = await job_store.sandbox.abandon_thread_sandbox(
            **fence, lost=True, detail="no native session", idle_timeout_seconds=1800
        )
        assert left is not None and left["context_status"] == "lost"

    await _assert_both_say(job_store, queued, _EARLIER_TURN)


async def _last_restore(pool: Any, store: Storage, message: dict[str, Any]) -> dict[str, Any]:
    """The claim whose report that the checkpoint is invalid is the last the group gets."""
    assert await store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await enrol_host(store, "runner-c", RESTORE_HOST)
    for delay in RESTORE_RETRY_DELAYS_S[: INVALID_REPORTS_OF_ONE_HOST - 1]:
        claim = await claim_on_host(store, "runner-c", RESTORE_HOST)
        assert claim is not None and claim["id"] == message["id"]
        await _hand_back(store, claim)
        await age_restore_failure(pool, delay)
    claim = await claim_on_host(store, "runner-c", RESTORE_HOST)
    assert claim is not None and claim["id"] == message["id"]
    goal = await store.goals.get_goal(thread_id=message["thread_id"])
    assert goal is not None and goal["state"] == "active"
    return claim


async def _hand_back(store: Storage, claim: dict[str, Any]) -> None:
    assert await store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="sandbox_checkpoint_invalid",
    )


async def test_a_message_handed_back_with_an_invalid_checkpoint(job_pool, job_store: Storage):
    job, _ = await covered(job_pool, job_store)
    message = await _queued_message(job_pool, job_store, job)

    await _hand_back(job_store, await _last_restore(job_pool, job_store, message))

    assert (await state(job_pool))["state"] == "lost"
    await _assert_both_say(job_store, message, _NOT_RESTORED)


async def test_a_message_behind_a_turn_that_found_the_checkpoint_invalid(
    job_pool, job_store: Storage
):
    job, _ = await covered(job_pool, job_store)
    message = await _queued_message(job_pool, job_store, job)
    claim = await _last_restore(job_pool, job_store, message)
    sandbox = await reserve(job_store, message, claim, "runner-c")
    behind = await append_follow_up(
        job_pool, parent_job_id=message["id"], user_id=job["user_id"], prompt="and this"
    )
    assert behind is not None and behind["state"] == "queued"

    left = await job_store.sandbox.abandon_thread_sandbox(
        **sandbox_fence(message, claim, sandbox),
        lost=False,
        checkpoint_valid=False,
        detail="sandbox restore failed",
        idle_timeout_seconds=1800,
    )

    assert left is not None and left["state"] == "lost"
    await _assert_both_say(job_store, behind, _NOT_RESTORED)

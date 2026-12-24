"""What a turn that ends before its prompt was admitted leaves of its chat's sandbox.

Nothing reached the agent, so the chat is as it was. Each case takes one turn
through the real store up to the point it ends at, then asks what the runner
and the host ask next: a claim for the chat's next message, and the next beat.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.support.agent_jobs import claim_job, reserve_shared_chat, shared_claim_attestation
from tests.support.db import due_stop
from tests.support.follow_ups import append_follow_up

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

HOST = "shared-runner"
CONTAINER = "container-unadmitted"
IDLE_TIMEOUT_S = 1800


def _fence(job, claim, sandbox):
    return {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }


async def _claim(store):
    return await claim_job(
        store,
        worker_id="next-worker",
        lease_ttl_seconds=60,
        host=HOST,
        host_credential_hash="test-credential-hash",
        claim_attestation=shared_claim_attestation(),
    )


async def _finish(store, job, claim, state):
    assert await store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state=state,
    )


async def _report_running(store, job, claim, sandbox, *, context_status):
    running = await store.sandbox.mark_thread_sandbox_running(
        **_fence(job, claim, sandbox), container_id=CONTAINER, context_status=context_status
    )
    assert running is not None and running["state"] == "running"


async def _first_turn(store):
    """A chat's first turn, up to its container's start."""
    job, claim, sandbox = await reserve_shared_chat(store)
    await _report_running(store, job, claim, sandbox, context_status="new")
    return job, claim, sandbox


async def _second_turn(pool, store, *, container_stopped=False):
    """A chat whose first turn settled, and its second turn's reservation."""
    first, claim, sandbox = await _first_turn(store)
    turn = {"residency_generation": sandbox["residency_generation"], "job_id": first["id"]}
    assert await store.sandbox.admit_thread_sandbox_turn(**_fence(first, claim, sandbox), **turn)
    assert await store.sandbox.settle_thread_sandbox(
        **_fence(first, claim, sandbox),
        **turn,
        context_status="live",
        native_session_id="native-1",
        idle_timeout_seconds=IDLE_TIMEOUT_S,
        base_sha=first["base_sha"],
    )
    await _finish(store, first, claim, "succeeded")
    if container_stopped:
        async with pool.acquire() as conn:
            await conn.execute("UPDATE agent_sandboxes SET state = 'stopped', idle_deadline = NULL")
    second = await append_follow_up(
        pool, parent_job_id=first["id"], user_id=first["user_id"], prompt="two"
    )
    claim = await _claim(store)
    assert claim is not None and claim["id"] == second["id"]
    reserved = await store.sandbox.reserve_thread_sandbox(
        thread_id=second["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=HOST,
        **{
            column: sandbox[column]
            for column in (
                "sandbox_id",
                "container_name",
                "runtime_id",
                "runtime_version",
                "sandbox_image_digest",
                "execution_profile",
            )
        },
    )
    assert reserved is not None
    return second, claim, reserved


async def _abandon(store, job, claim, sandbox, *, lost=False):
    """What the runner does first when a turn ends before its prompt was admitted."""
    left = await store.sandbox.abandon_thread_sandbox(
        **_fence(job, claim, sandbox),
        lost=lost,
        detail="cancelled by owner before prompt admission",
        idle_timeout_seconds=IDLE_TIMEOUT_S,
    )
    assert left is not None
    return left


async def _beat(store, job, sandbox, *, running=True, resident_state="restarting"):
    """One beat of the host, which let go of the chat; whether it is told to stop the container."""
    group = {
        "thread_id": job["thread_id"],
        "sandbox_id": sandbox["sandbox_id"],
        "container_id": CONTAINER,
        "sandbox_generation": sandbox["generation"],
    }
    await store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[
            {
                **group,
                "running": running,
                "activity_active": False,
                "idle_remaining_seconds": IDLE_TIMEOUT_S - 10 if running else None,
                "members": [
                    {
                        "thread_id": job["thread_id"],
                        "activation_generation": sandbox["activation_generation"],
                        # A report older than the membership is not taken.
                        "process_generation": sandbox["process_generation"],
                        "residency_generation": sandbox["residency_generation"],
                        "resident_state": resident_state,
                    }
                ],
            }
        ],
    )
    if not running:
        return None
    return await due_stop(store.sandbox)(host=HOST, **group)


def _assert_idles_out(row):
    remaining = row["idle_deadline"] - datetime.now(UTC)
    assert timedelta(0) < remaining <= timedelta(seconds=IDLE_TIMEOUT_S)


async def _assert_next_message_is_claimed(pool, store, job):
    queued = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="the next message"
    )
    claim = await _claim(store)
    assert claim is not None and claim["id"] == queued["id"]


@pytest.mark.parametrize("turn", ["first", "second"])
@pytest.mark.parametrize("abandoned", [True, False], ids=["abandoned", "only-finished"])
async def test_the_chats_next_message_can_be_claimed_at_once(job_pool, job_store, turn, abandoned):
    """The container runs and lost nothing, so the message must not wait for a beat."""
    if turn == "first":
        job, claim, sandbox = await _first_turn(job_store)
    else:
        job, claim, sandbox = await _second_turn(job_pool, job_store)
    if abandoned:
        await _abandon(job_store, job, claim, sandbox)
    # Without it, the finish releases the sandbox: the runner's abandon failed, or the
    # control plane ended the turn itself.
    await _finish(job_store, job, claim, "cancelled")

    left = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert left["state"] == "running"
    _assert_idles_out(left)
    await _assert_next_message_is_claimed(job_pool, job_store, job)


@pytest.mark.parametrize("turn", ["first", "second"])
async def test_the_hosts_next_beat_agrees_with_what_was_left(job_pool, job_store, turn):
    if turn == "first":
        job, claim, sandbox = await _first_turn(job_store)
    else:
        job, claim, sandbox = await _second_turn(job_pool, job_store)
    left = await _abandon(job_store, job, claim, sandbox)
    await _finish(job_store, job, claim, "cancelled")

    # The host names the member's process as the database does, and is told to stop nothing.
    stop = await _beat(job_store, job, sandbox, resident_state=left["resident_state"])

    assert stop is None
    after = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert (after["state"], after["resident_state"]) == (left["state"], left["resident_state"])
    _assert_idles_out(after)
    await _assert_next_message_is_claimed(job_pool, job_store, job)


@pytest.mark.parametrize("container_runs", [True, False])
@pytest.mark.parametrize("abandoned", [True, False], ids=["abandoned", "only-finished"])
async def test_a_start_that_was_never_reported_is_settled_by_the_next_beat(
    job_pool, job_store, abandoned, container_runs
):
    """The group was stopped, and only the host knows whether the start took place."""
    job, claim, sandbox = await _second_turn(job_pool, job_store, container_stopped=True)
    assert sandbox["state"] == "starting"
    if abandoned:
        await _abandon(job_store, job, claim, sandbox)
    await _finish(job_store, job, claim, "cancelled")
    left = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert left["state"] == "stopping" and left["idle_deadline"] is None

    assert await _beat(job_store, job, sandbox, running=container_runs) is None

    after = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert after["state"] == ("running" if container_runs else "stopped")
    await _assert_next_message_is_claimed(job_pool, job_store, job)


async def test_a_lost_chats_container_is_stopped_by_the_next_beat(job_pool, job_store):
    job, claim, sandbox = await _second_turn(job_pool, job_store)

    left = await _abandon(job_store, job, claim, sandbox, lost=True)

    assert left["state"] == "stopping" and left["idle_deadline"] is None
    stop = await _beat(job_store, job, sandbox, resident_state="lost")
    assert stop is not None and stop["reason"] == "lost"


async def test_a_process_the_host_kept_is_live_again_from_its_next_beat(job_pool, job_store):
    """The host keeps the CLI of an earlier turn, which this one sent nothing."""
    job, claim, sandbox = await _second_turn(job_pool, job_store)
    await _abandon(job_store, job, claim, sandbox)
    await _finish(job_store, job, claim, "cancelled")

    stop = await _beat(job_store, job, sandbox, resident_state="live")

    assert stop is None
    left = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert (left["resident_state"], left["state"]) == ("live", "running")
    await _assert_next_message_is_claimed(job_pool, job_store, job)

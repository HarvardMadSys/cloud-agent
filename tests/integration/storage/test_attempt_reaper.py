"""What the attempt reaper does to a turn, for the ends other modules do not reach.

An expired attempt leaves its turn queued, failed or cancelled, depending on
its chat's membership, its group's restore, a pending cancel and the attempts
already spent. ``test_agent_job_store.py``, ``test_goal_store.py``,
``test_lock_order.py`` and ``test_sandbox_restore_store.py`` cover the turns
that fail or go back to the queue. This module covers the cancelled ones, a
group whose restores ran out, an attempt its turn has moved on from, and one
another writer holds.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    expire_attempt as _expire_attempt,
    reserve_shared_chat as _reserve_shared_chat,
)
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    RESTORE_HOST as _RESTORE_HOST,
    claim_on_host as _claim_on_host,
    covered as _covered,
    enrol_host as _host,
    reserve as _reserve,
    sandbox_fence as _fence,
    state as _group_state,
)

from cloud_agent_shared.sandbox_restore import MAX_RESTORE_ATTEMPTS

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: A detail the turn carries before it is reaped, to see which ends replace it.
_EARLIER = "a note from before the lease expired"


async def _set_detail(pool: Any, job_id: str, detail: str | None) -> None:
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET detail = $2 WHERE id = $1", job_id, detail)


async def _turn(pool: Any, job_id: str) -> dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, detail, terminal_resume_pending FROM agent_jobs WHERE id = $1", job_id
        )
    assert row is not None
    return dict(row)


async def _attempt(pool: Any, attempt_id: int) -> dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT status, context_status FROM agent_attempts WHERE id = $1", attempt_id
        )
    assert row is not None
    return dict(row)


async def _slots_used(pool: Any, host: str) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT slots_used FROM agent_runner_hosts WHERE host = $1", host
        )


async def _admit(store: Storage, job: dict, claim: dict, sandbox: dict) -> None:
    fence = _fence(job, claim, sandbox)
    assert await store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-shared-one", context_status="new"
    )
    assert await store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )


async def _settle_context(store: Storage, job: dict, claim: dict, sandbox: dict) -> None:
    assert await store.sandbox.settle_thread_sandbox(
        **_fence(job, claim, sandbox),
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-shared-settled",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )


async def _last_restore(pool: Any, store: Storage) -> tuple[dict, dict]:
    """A turn whose host reserved its chat's group for the last restore it may try."""
    job, _ = await _covered(pool, store)
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await store.host_pool.remove_host(host="runner-a") == "ok"
    await _host(store, "runner-c", _RESTORE_HOST)
    claim = await _claim_on_host(store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    await _reserve(store, follow_up, claim, "runner-c")
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET restore_attempts = $1 WHERE restore_attempt_id = $2",
            MAX_RESTORE_ATTEMPTS,
            claim["attempt_id"],
        )
    return follow_up, claim


@pytest.mark.parametrize("detail", [None, _EARLIER])
async def test_a_cancel_its_worker_never_answered_ends_the_turn_cancelled(
    job_pool, job_store: Storage, detail: str | None
):
    """A pending cancel wins over the retry budget, and leaves the turn's detail alone."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    assert await job_store.attempt_commands.request_cancel(job_id=job["id"]) == "running"
    await _set_detail(job_pool, job["id"], detail)
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])

    actions = await job_store.attempt_commands.reap_expired(max_attempts=1)

    assert actions == [
        {"job_id": job["id"], "attempt_id": claim["attempt_id"], "action": "cancelled"}
    ]
    assert await _turn(job_pool, job["id"]) == {
        "state": "cancelled",
        "detail": detail,
        "terminal_resume_pending": True,
    }
    assert await _slots_used(job_pool, "runner-a") == 0


async def test_a_cancelled_turn_that_became_indeterminate_loses_its_context(
    job_pool, job_store: Storage
):
    """The prompt may have run: the chat is lost, though its turn reads cancelled."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _admit(job_store, job, claim, sandbox)
    queued = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert queued is not None and queued["state"] == "queued"
    assert await job_store.attempt_commands.request_cancel(job_id=job["id"]) == "running"
    await _set_detail(job_pool, job["id"], _EARLIER)
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])

    actions = await job_store.attempt_commands.reap_expired(max_attempts=3)

    assert actions == [
        {
            "job_id": job["id"],
            "attempt_id": claim["attempt_id"],
            "action": "cancelled",
            "cleanup_residency": {
                "thread_id": job["thread_id"],
                "generation": sandbox["residency_generation"],
                "host": "shared-runner",
            },
        }
    ]
    assert await _turn(job_pool, job["id"]) == {
        "state": "cancelled",
        "detail": "cancelled after an indeterminate retained Agent CLI turn",
        "terminal_resume_pending": True,
    }
    assert (await _attempt(job_pool, claim["attempt_id"]))["context_status"] == "lost"
    member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert member is not None
    assert member["context_status"] == "lost"
    assert member["last_error"] == "attempt lease expired after prompt admission"
    assert (await _turn(job_pool, queued["id"]))["state"] == "failed"


async def test_a_cancelled_turn_that_had_settled_keeps_its_context(job_pool, job_store: Storage):
    """Only the finish was lost: the turn reads cancelled and the next one may run."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _admit(job_store, job, claim, sandbox)
    await _settle_context(job_store, job, claim, sandbox)
    queued = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert queued is not None and queued["state"] == "queued"
    assert await job_store.attempt_commands.request_cancel(job_id=job["id"]) == "running"
    await _set_detail(job_pool, job["id"], _EARLIER)
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])

    actions = await job_store.attempt_commands.reap_expired(max_attempts=3)

    assert actions == [
        {"job_id": job["id"], "attempt_id": claim["attempt_id"], "action": "cancelled"}
    ]
    assert await _turn(job_pool, job["id"]) == {
        "state": "cancelled",
        "detail": "cancelled after the Agent CLI turn settled",
        "terminal_resume_pending": True,
    }
    member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert member is not None
    assert member["context_status"] == "live"
    assert member["active_attempt_id"] is None
    assert member["admitted_job_id"] is None
    assert member["last_error"] == "job finalization expired after context settlement"
    assert (await _turn(job_pool, queued["id"]))["state"] == "queued"


@pytest.mark.parametrize("cancel", [False, True])
async def test_the_last_restore_expiring_ends_the_turn_with_the_group(
    job_pool, job_store: Storage, cancel: bool
):
    """The group is lost with its last restore, and no turn of the chat can run again."""
    turn, claim = await _last_restore(job_pool, job_store)
    waiting = await append_follow_up(
        job_pool, parent_job_id=turn["id"], user_id="user-1", prompt="and then this"
    )
    assert waiting is not None and waiting["state"] == "queued"
    if cancel:
        assert await job_store.attempt_commands.request_cancel(job_id=turn["id"]) == "running"
    await _set_detail(job_pool, turn["id"], _EARLIER)
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])

    actions = await job_store.attempt_commands.reap_expired(max_attempts=3)

    ended = "cancelled" if cancel else "failed"
    # Nothing was admitted, so there is no residency for the host to clean up.
    assert actions == [{"job_id": turn["id"], "attempt_id": claim["attempt_id"], "action": ended}]
    assert await _turn(job_pool, turn["id"]) == {
        "state": ended,
        "detail": (
            _EARLIER
            if cancel
            else f"the sandbox could not be restored after {MAX_RESTORE_ATTEMPTS} attempts"
        ),
        "terminal_resume_pending": True,
    }
    assert (await _group_state(job_pool))["state"] == "lost"
    member = await job_store.sandbox.thread_sandbox(thread_id=turn["thread_id"])
    assert member is not None and member["active_attempt_id"] is None
    assert (await _turn(job_pool, waiting["id"]))["state"] == "failed"
    assert await _slots_used(job_pool, "runner-c") == 0


@pytest.mark.parametrize(
    ("state", "current"),
    [("running", False), ("cancelled", True)],
    ids=["its-attempt-is-another", "the-turn-already-ended"],
)
@pytest.mark.parametrize("context", ["none", "admitted", "settled"])
async def test_an_attempt_its_turn_moved_on_from_is_only_closed(
    job_pool, job_store: Storage, state: str, current: bool, context: str
):
    """The attempt, its membership and its slot are given back; the turn is not written."""
    if context == "none":
        job = await _create_job(job_store)
        claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
        assert claim is not None
    else:
        job, claim, sandbox = await _reserve_shared_chat(job_store)
        await _admit(job_store, job, claim, sandbox)
        if context == "settled":
            await _settle_context(job_store, job, claim, sandbox)
    host = "runner-a" if context == "none" else "shared-runner"
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = $2, detail = $3, terminal_resume_pending = FALSE, "
            "current_attempt_id = CASE WHEN $4 THEN current_attempt_id END WHERE id = $1",
            job["id"],
            state,
            _EARLIER,
            current,
        )
    assert await _slots_used(job_pool, host) == 1
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])

    (action,) = await job_store.attempt_commands.reap_expired(max_attempts=1)

    assert action["action"] == "closed_stale"
    # The lost member's process is still the host's to clean up.
    assert ("cleanup_residency" in action) is (context == "admitted")
    assert await _turn(job_pool, job["id"]) == {
        "state": state,
        "detail": _EARLIER,
        "terminal_resume_pending": False,
    }
    assert (await _attempt(job_pool, claim["attempt_id"]))["status"] == "superseded"
    if context != "none":
        member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
        assert member is not None
        assert member["context_status"] == ("lost" if context == "admitted" else "live")
        assert member["admitted_job_id"] is None
    assert await _slots_used(job_pool, host) == 0


@pytest.mark.parametrize(
    "residency",
    ["residency_generation = 0", "residency_status = 'none'"],
    ids=["never-minted", "already-released"],
)
async def test_a_lost_member_without_a_residency_names_none_to_clean_up(
    job_pool, job_store: Storage, residency: str
):
    job, claim, _sandbox = await _reserve_shared_chat(job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            f"UPDATE agent_thread_sandbox_memberships SET {residency} WHERE thread_id = $1",
            job["thread_id"],
        )
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])

    actions = await job_store.attempt_commands.reap_expired(max_attempts=3)

    assert actions == [{"job_id": job["id"], "attempt_id": claim["attempt_id"], "action": "failed"}]
    assert (await _attempt(job_pool, claim["attempt_id"]))["context_status"] == "lost"


@pytest.mark.parametrize("table", ["agent_attempts", "agent_jobs", "agent_threads"])
async def test_an_attempt_another_writer_holds_waits_for_the_next_pass(
    job_pool, job_store: Storage, table: str
):
    """The reaper skips a held attempt, turn or conversation, and writes nothing."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])
    held = {
        "agent_attempts": claim["attempt_id"],
        "agent_jobs": job["id"],
        "agent_threads": job["thread_id"],
    }[table]
    async with job_pool.acquire() as writer, writer.transaction():
        await writer.execute(f"SELECT 1 FROM {table} WHERE id = $1 FOR UPDATE", held)
        assert await job_store.attempt_commands.reap_expired(max_attempts=3) == []
    assert (await _attempt(job_pool, claim["attempt_id"]))["status"] == "running"
    assert (await _turn(job_pool, job["id"]))["state"] == "running"

    actions = await job_store.attempt_commands.reap_expired(max_attempts=3)

    assert actions == [{"job_id": job["id"], "attempt_id": claim["attempt_id"], "action": "queued"}]

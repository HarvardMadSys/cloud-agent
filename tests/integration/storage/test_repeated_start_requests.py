"""A starting turn's requests, repeated because the answer to the first was lost."""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import (
    claim_job,
    expire_attempt,
    reserve_shared_chat,
    shared_claim_attestation,
)
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    RESTORE_HOST,
    claim_on_host,
    covered,
    enrol_host,
    reserve,
    sandbox_fence,
    state,
)
from tests.support.session_forks import run_turn

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOST = "shared-runner"
_CONTAINER = "container-lock-order"


async def _claim(store: Storage) -> dict[str, Any]:
    claim = await claim_job(
        store,
        worker_id="shared-worker",
        lease_ttl_seconds=60,
        host=_HOST,
        host_credential_hash="test-credential-hash",
        claim_attestation=shared_claim_attestation(),
    )
    assert claim is not None
    return claim


async def _follow_up(pool, store: Storage) -> tuple[dict[str, Any], dict[str, Any]]:
    """A chat with one settled turn, its next one claimed, and its group as claimed."""
    job, first, sandbox = await reserve_shared_chat(store)
    await run_turn(store, job, first, sandbox, container_id=_CONTAINER)
    assert await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="next"
    )
    claim = await _claim(store)
    return claim, claim["thread_sandbox"]


async def _reserve(store: Storage, claim: dict, group: dict) -> dict[str, Any] | None:
    return await store.sandbox.reserve_thread_sandbox(
        thread_id=claim["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=_HOST,
        **{
            key: group[key]
            for key in (
                "sandbox_id",
                "container_name",
                "runtime_id",
                "runtime_version",
                "sandbox_image_digest",
                "execution_profile",
            )
        },
    )


async def _open_residency(store: Storage, claim: dict, group: dict) -> int:
    """What ``sandbox/residency`` writes for one request; the generation it answers."""
    fence = {
        "thread_id": claim["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_id": group["sandbox_id"],
    }
    residency = await store.residency.establish_residency(host=_HOST, ttl_seconds=1800, **fence)
    assert residency is not None
    generation = int(residency["generation"])
    assert await store.sandbox.record_shared_thread_residency(
        **fence, residency_generation=generation
    )
    return generation


async def test_every_request_of_a_starting_turn_may_be_made_twice(job_pool, job_store: Storage):
    """The first of each pair was carried out, and only its answer never arrived."""
    claim, group = await _follow_up(job_pool, job_store)

    first = await _reserve(job_store, claim, group)
    reserved = await _reserve(job_store, claim, group)
    assert first is not None and reserved is not None
    assert reserved["activation_generation"] == first["activation_generation"]
    # The host starts under the fence it was answered, which must be the current one.
    assert reserved["start_seq"] > first["start_seq"]
    current = await job_store.sandbox.thread_sandbox(thread_id=claim["thread_id"])
    assert current is not None and current["start_seq"] == reserved["start_seq"]

    fence = sandbox_fence(claim, claim, reserved)
    marked = [
        await job_store.sandbox.mark_thread_sandbox_running(
            **fence, container_id=_CONTAINER, context_status="restored"
        )
        for _ in range(2)
    ]
    assert marked[0] is not None and marked[1] is not None
    for field in ("state", "container_id", "context_status", "resident_state"):
        assert marked[1][field] == marked[0][field]
    assert marked[1]["state"] == "running"

    unheard = await _open_residency(job_store, claim, group)
    residency = await _open_residency(job_store, claim, group)
    assert residency == unheard + 1

    process = {"process_generation": 1, **fence}
    # The replaced residency can start nothing, so its lost credential serves nobody.
    assert not await job_store.sandbox.record_thread_sandbox_process(
        residency_generation=unheard, **process
    )
    for _ in range(2):
        assert await job_store.sandbox.record_thread_sandbox_process(
            residency_generation=residency, **process
        )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=residency, job_id=claim["id"]
    )


async def test_a_restoring_groups_reservation_may_be_made_twice(job_pool, job_store: Storage):
    """The repeat is a newer activation, which the group's restore goes on under."""
    job, _ = await covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", RESTORE_HOST)
    claim = await claim_on_host(job_store, "runner-c", RESTORE_HOST)
    assert claim is not None

    await reserve(job_store, follow_up, claim, "runner-c")
    reserved = await reserve(job_store, follow_up, claim, "runner-c")

    assert reserved["state"] == "restoring"
    assert reserved["restore"]["checkpoint_id"] == "c" * 32
    assert (await state(job_pool))["restore_attempts"] == 1
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **sandbox_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    assert (await state(job_pool))["state"] == "running"


@pytest.mark.parametrize("follow_up", [False, True])
async def test_a_reservation_the_host_never_heard_of_goes_back_with_its_claim(
    job_pool, job_store: Storage, follow_up
):
    """The host can name no activation to abandon: its release alone frees the chat."""
    if follow_up:
        claim, group = await _follow_up(job_pool, job_store)
        assert await _reserve(job_store, claim, group) is not None
    else:
        _job, claim, group = await reserve_shared_chat(job_store)

    assert await job_store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="control_plane_unavailable",
    )

    again = await _claim(job_store)
    assert (again["id"], again["attempt_no"]) == (claim["id"], 2)
    assert again["thread_sandbox"]["context_status"] != "lost"
    reserved = await _reserve(job_store, again, group)
    assert reserved is not None
    assert reserved["native_session_id"] == ("native-lock-order" if follow_up else None)
    async with job_pool.acquire() as conn:
        spent = await conn.fetchval(
            "SELECT count(*) FROM agent_attempts WHERE job_id = $1 AND status <> 'aborted'",
            claim["id"],
        )
    assert spent == 1


async def test_a_stopped_turn_whose_reservation_was_not_answered_ends_cancelled(
    job_pool, job_store: Storage
):
    _job, claim, _group = await reserve_shared_chat(job_store)
    await job_store.attempt_commands.request_cancel(job_id=claim["id"])

    assert await job_store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="control_plane_unavailable",
        retry_after_seconds=30,
    )

    turn = await job_store.conversation_queries.get_job(claim["id"])
    assert turn is not None and turn["state"] == "cancelled"
    chat = await job_store.sandbox.thread_sandbox(thread_id=claim["thread_id"])
    assert chat is not None and chat["context_status"] == "new"


async def _release(store: Storage, claim: dict, reason: str) -> None:
    assert await store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason=reason,
    )


async def _age(pool, claim: dict, by: str) -> None:
    """Move every end of the turn's attempts so far ``by`` into the past."""
    await pool.execute(
        "UPDATE agent_attempts SET finished_at = finished_at - $2::text::interval "
        "WHERE job_id = $1",
        claim["id"],
        by,
    )


async def _as_released_by(pool, claim: dict, release: str) -> None:
    """Leave of the attempt's reason only what a control plane of that release wrote.

    An earlier one wrote no ``release_reason``. The reason in the event is changed for this one,
    to show that the claim does not read it.
    """
    if release == "earlier":
        assert await pool.fetchval(
            "UPDATE agent_attempts SET release_reason = NULL WHERE id = $1 RETURNING TRUE",
            claim["attempt_id"],
        )
    else:
        assert await pool.fetchval(
            """UPDATE agent_job_events SET payload = '{"reason": "not_read"}'
            WHERE attempt_id = $1 AND event_type = 'attempt_aborted' RETURNING TRUE""",
            claim["attempt_id"],
        )


@pytest.mark.parametrize(
    "releases",
    [
        pytest.param(("this",), id="released-by-this-release"),
        pytest.param(("earlier",), id="released-by-an-earlier-one"),
        pytest.param(("earlier", "this"), id="released-before-and-after-the-upgrade"),
        pytest.param(("this", "earlier"), id="released-after-a-rollback"),
    ],
)
async def test_a_claim_says_how_often_its_sandbox_manager_was_away(
    job_pool, job_store: Storage, releases
):
    """And since when, by which the host decides that the turn has waited long enough."""
    by = itertools.cycle(releases)
    _job, claim, _group = await reserve_shared_chat(job_store)
    assert (claim["unserved_attempts"], claim["unserved_seconds"]) == (0, 0)

    for reason, before, seconds in (
        ("sandbox_manager_unavailable", 1, 240),
        ("control_plane_unavailable", 1, 480),
        ("sandbox_manager_unavailable", 2, 720),
        ("sandbox_manager_unavailable", 3, 960),
    ):
        await _release(job_store, claim, reason)
        await _as_released_by(job_pool, claim, next(by))
        await _age(job_pool, claim, "4 minutes")
        claim = await _claim(job_store)
        assert claim["unserved_attempts"] == before
        assert claim["unserved_seconds"] == pytest.approx(seconds, abs=30)

    await _age(job_pool, claim, "1 hour")
    # A new absence, an hour after the last one.
    for before, seconds in ((4, 0), (5, 240)):
        await _release(job_store, claim, "sandbox_manager_unavailable")
        await _as_released_by(job_pool, claim, next(by))
        claim = await _claim(job_store)
        assert claim["unserved_attempts"] == before
        assert claim["unserved_seconds"] == pytest.approx(seconds, abs=30)
        await _age(job_pool, claim, "4 minutes")


async def test_attempts_that_ended_otherwise_are_no_returns(job_pool, job_store: Storage):
    """An expired lease, and a hand-back that left no reason at all."""
    _job, claim, _group = await reserve_shared_chat(job_store)
    await _release(job_store, claim, "sandbox_manager_unavailable")
    await job_pool.execute("UPDATE agent_attempts SET release_reason = NULL")
    await job_pool.execute("DELETE FROM agent_job_events WHERE event_type = 'attempt_aborted'")
    claim = await _claim(job_store)
    assert (claim["unserved_attempts"], claim["unserved_seconds"]) == (0, 0)

    await expire_attempt(job_pool, job_store, claim["attempt_id"])
    assert [action["action"] for action in await job_store.attempt_commands.reap_expired()] == [
        "queued"
    ]
    claim = await _claim(job_store)
    assert (claim["unserved_attempts"], claim["unserved_seconds"]) == (0, 0)

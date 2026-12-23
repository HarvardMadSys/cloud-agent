"""Real Postgres checks for a stop a host reports with the checkpoint it took.

A sandbox manager that restarts stops an idle container before its idle deadline
and uploads a checkpoint. The chat can leave its host only through that
checkpoint, so the beat that brings it must record the stop and set the restore
point, and must never do either to a group that has started again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_host_move_out_store import _moving_out, _on_machine
from tests.support import sandbox_restores as restores
from tests.support.admin_sandboxes import seed
from tests.support.follow_ups import append_follow_up
from tests.support.host_heartbeats import reported
from tests.support.session_forks import materialized

from cloud_agent.api import hosts
from cloud_agent.schemas.hosts import HostHeartbeatRequest

if TYPE_CHECKING:
    from cloud_agent.schemas.hosts import HostHeartbeatResponse
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

SANDBOX = "asbx_restore"
CHECKPOINT = "c" * 32


async def _execute(pool, sql: str, *args: Any) -> None:
    async with pool.acquire() as conn:
        await conn.execute(sql, *args)


async def _group(pool) -> dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id = $1", SANDBOX)
    return dict(row)


async def _member(pool, thread_id: str) -> dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM agent_thread_sandbox_memberships WHERE thread_id = $1", thread_id
        )
    return dict(row)


async def _beat(
    store: Storage, group: dict, job: dict, *, running: bool, checkpoint: dict | None = None
) -> HostHeartbeatResponse:
    """One beat of ``runner-a``: an idle container with 20 minutes left, or a stopped one."""
    row = {
        "thread_id": job["thread_id"],
        "sandbox_id": group["sandbox_id"],
        "container_id": "container-aa",
        "generation": group["generation"],
        "activation_generation": 1,
        "running": running,
        "activity_active": False,
        "idle_remaining_seconds": 1200 if running else None,
        "members": [reported(job["thread_id"], resident_state="live" if running else "stopped")],
        "checkpoint": checkpoint,
    }
    return await hosts.heartbeat_host(
        HostHeartbeatRequest.model_validate(
            {
                "retained_sandboxes": [row],
                "sandbox_image_digest": restores.BASE,
                "capabilities": restores.ARCHIVE_HOST,
                "sandbox_archive_settings_applied_revision": 1,
            }
        ),
        host={"host": "runner-a", "credential_hash": "runner-a-hash"},
        store=store,
    )


async def _idle_group(pool, store: Storage) -> tuple[dict, dict]:
    """A chat whose turn is done, in a running container with 20 idle minutes left."""
    job, group = await restores.settled_stopped_group(pool, store)
    await _execute(pool, "UPDATE agent_sandboxes SET state = 'running' WHERE id = $1", SANDBOX)
    await _beat(store, group, job, running=True)
    row = await _group(pool)
    assert row["state"] == "running" and row["idle_deadline"] is not None
    return job, group


async def _follow_up(pool, job: dict) -> dict:
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    return follow_up


@pytest.mark.parametrize("deadline", ["20 minutes left", "none"])
async def test_the_beat_that_brings_the_checkpoint_records_the_stop_and_the_restore_point(
    job_pool, job_store: Storage, deadline: str
):
    job, group = await _idle_group(job_pool, job_store)
    if deadline == "none":
        # A terminal was open when the manager restarted.
        await _execute(job_pool, "UPDATE agent_sandboxes SET idle_deadline = NULL")

    answer = await _beat(
        job_store, group, job, running=False, checkpoint=restores.receipt(group, job)
    )

    row = await _group(job_pool)
    assert (row["state"], row["idle_deadline"]) == ("stopped", None)
    assert row["restore_checkpoint_id"] == CHECKPOINT
    assert (await _member(job_pool, job["thread_id"]))["resident_state"] == "stopped"
    assert answer.checkpoints_held == [CHECKPOINT]


async def test_a_chat_leaves_a_host_that_was_redeployed_and_then_removed(
    job_pool, job_store: Storage
):
    job, group = await _idle_group(job_pool, job_store)
    await restores.enrol_host(job_store, "runner-b", restores.RESTORE_HOST)
    await _beat(job_store, group, job, running=False, checkpoint=restores.receipt(group, job))
    follow_up = await _follow_up(job_pool, job)

    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"

    claim = await restores.claim_on_host(job_store, "runner-b", restores.RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    assert claim["thread_sandbox"]["state"] == "restoring"


async def test_a_chat_survives_its_machine_ending_after_the_checkpoint(
    job_pool, job_store: Storage
):
    job, group = await _idle_group(job_pool, job_store)
    await _on_machine(job_pool, "ended", observed_state="ready")
    await _beat(job_store, group, job, running=False, checkpoint=restores.receipt(group, job))

    await job_store.compute_resources.observe_allocation(
        allocation_id="ended", observation={"observed_state": "terminated"}
    )
    await _execute(
        job_pool,
        "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '20 minutes' "
        "WHERE host = 'runner-a'",
    )
    lost = await job_store.compute_resources.lose_reclaimed_groups(
        allocation_id="ended", quiet_seconds=600
    )

    assert lost == []
    assert (await _group(job_pool))["state"] == "cold"


async def test_a_host_moving_out_hands_the_group_over_on_the_same_beat(
    job_pool, job_store: Storage
):
    job, group = await _idle_group(job_pool, job_store)
    await _moving_out(job_pool)

    await _beat(job_store, group, job, running=False, checkpoint=restores.receipt(group, job))

    assert (await _group(job_pool))["state"] == "cold"


@pytest.mark.parametrize(
    "changes",
    [
        {"start_seq": None},
        {"container_id": "container-bb"},
        {"generation": 2},
        {"sandbox_id": "asbx_another"},
    ],
    ids=["unfenced run", "another container", "another generation", "another sandbox"],
)
async def test_a_checkpoint_of_anything_else_leaves_the_idle_deadline_to_decide(
    job_pool, job_store: Storage, changes: dict
):
    job, group = await _idle_group(job_pool, job_store)
    before = await _group(job_pool)

    await _beat(
        job_store, group, job, running=False, checkpoint=restores.receipt(group, job, **changes)
    )

    after = await _group(job_pool)
    assert (after["state"], after["idle_deadline"]) == ("running", before["idle_deadline"])
    assert after["restore_checkpoint_id"] is None


async def test_a_late_checkpoint_of_an_earlier_run_does_not_stop_the_next_one(
    job_pool, job_store: Storage
):
    """A file request starts the container again; a beat from before it arrives after."""
    job, group = await _idle_group(job_pool, job_store)
    earlier = restores.receipt(group, job)
    await job_store.sandbox.fence_workspace_start(
        thread_id=job["thread_id"], host="runner-a", generation=1
    )

    # Before the host has reported the new run, and after.
    for _ in range(2):
        await _beat(job_store, group, job, running=False, checkpoint=earlier)
        row = await _group(job_pool)
        assert row["state"] == "running" and row["idle_deadline"] is not None
        assert row["restore_checkpoint_id"] is None
        await _beat(job_store, group, job, running=True)

    # The run's own checkpoint does.
    fenced = (await _group(job_pool))["start_seq"]
    later = restores.receipt(group, job, start_seq=fenced, checkpoint_id="d" * 32)
    await _beat(job_store, group, job, running=False, checkpoint=later)
    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("stopped", "d" * 32)


async def test_a_claimed_turn_keeps_its_sandbox_whenever_the_checkpoint_arrives(
    job_pool, job_store: Storage
):
    """The receipt comes between the claim and the reservation, and again after it."""
    job, group = await _idle_group(job_pool, job_store)
    receipt = restores.receipt(group, job)
    follow_up = await _follow_up(job_pool, job)
    claim = await restores.claim_on_host(job_store, "runner-a", restores.ARCHIVE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]

    await _beat(job_store, group, job, running=False, checkpoint=receipt)
    assert (await _group(job_pool))["restore_checkpoint_id"] == CHECKPOINT

    reserved = await restores.reserve(job_store, follow_up, claim, "runner-a")
    assert reserved["start_seq"] == group["start_seq"] + 1
    await _beat(job_store, group, job, running=False, checkpoint=receipt)
    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("starting", None)
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **restores.sandbox_fence(follow_up, claim, reserved),
        container_id="container-aa",
        context_status="live",
    )
    await _beat(job_store, group, job, running=False, checkpoint=receipt)
    assert (await _group(job_pool))["state"] == "running"
    assert (await _member(job_pool, job["thread_id"]))["active_attempt_id"] == claim["attempt_id"]


async def test_a_turn_whose_own_start_was_checkpointed_is_not_stopped(job_pool, job_store: Storage):
    """A start that fails its network check stops the container and checkpoints it.

    That checkpoint names the fence of the turn that is still running.
    """
    job, group = await _idle_group(job_pool, job_store)
    follow_up = await _follow_up(job_pool, job)
    claim = await restores.claim_on_host(job_store, "runner-a", restores.ARCHIVE_HOST)
    assert claim is not None
    reserved = await restores.reserve(job_store, follow_up, claim, "runner-a")
    assert (await _group(job_pool))["state"] == "running"

    await _beat(
        job_store,
        group,
        job,
        running=False,
        checkpoint=restores.receipt(group, job, start_seq=reserved["start_seq"]),
    )

    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("running", None)


async def test_an_open_operation_keeps_the_group_until_it_ends(job_pool, job_store: Storage):
    job, group = await _idle_group(job_pool, job_store)
    receipt = restores.receipt(group, job)
    await _execute(job_pool, "UPDATE agent_sandboxes SET active_operation_count = 1")

    await _beat(job_store, group, job, running=False, checkpoint=receipt)
    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("running", None)

    # The receipt is recorded by now, and the host's next full beat repeats it.
    await _execute(job_pool, "UPDATE agent_sandboxes SET active_operation_count = 0")
    await _beat(job_store, group, job, running=False, checkpoint=receipt)
    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("stopped", CHECKPOINT)


async def test_a_repeated_receipt_sets_the_restore_point_its_group_missed(
    job_pool, job_store: Storage, monkeypatch
):
    """A group stopped without the restore point its recorded checkpoint is."""
    job, group = await restores.covered(job_pool, job_store)
    receipt = restores.receipt(group, job)
    await _execute(job_pool, "UPDATE agent_sandboxes SET restore_checkpoint_id = NULL")

    answer = await _beat(job_store, group, job, running=False, checkpoint=receipt)

    assert (await _group(job_pool))["restore_checkpoint_id"] == CHECKPOINT
    assert answer.checkpoints_held == [CHECKPOINT]

    # Once it is set, a repeated receipt is only looked up.
    async def recorded_again(**_kwargs: Any) -> bool:
        raise AssertionError("a receipt that changes nothing was recorded again")

    monkeypatch.setattr(job_store.sandbox, "record_sandbox_checkpoint", recorded_again)
    answer = await _beat(job_store, group, job, running=False, checkpoint=receipt)
    assert answer.checkpoints_held == [CHECKPOINT]


@pytest.mark.parametrize("spoil", ["started again", "recreated", "moved"])
async def test_a_repeated_receipt_of_an_earlier_state_sets_no_restore_point(
    job_pool, job_store: Storage, spoil: str
):
    job, group = await restores.covered(job_pool, job_store)
    receipt = restores.receipt(group, job)
    changed = {
        "started again": "start_seq = start_seq + 1",
        "recreated": "container_id = 'container-bb'",
        "moved": "generation = generation + 1",
    }[spoil]
    await _execute(job_pool, f"UPDATE agent_sandboxes SET restore_checkpoint_id = NULL, {changed}")

    assert await job_store.sandbox.recorded_sandbox_checkpoints(checkpoint_ids=[CHECKPOINT]) == {
        CHECKPOINT: "runner-a"
    }
    assert not await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=receipt
    )
    assert (await _group(job_pool))["restore_checkpoint_id"] is None


async def test_a_repeated_receipt_does_not_replace_a_newer_restore_point(
    job_pool, job_store: Storage
):
    job, group = await restores.covered(job_pool, job_store)
    newer = restores.receipt(group, job, checkpoint_id="d" * 32)
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=newer
    )

    assert not await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=restores.receipt(group, job)
    )

    assert (await _group(job_pool))["restore_checkpoint_id"] == "d" * 32


async def _checkpoint_states(pool) -> dict[str, str]:
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT id, state FROM agent_sandbox_checkpoints")
    return {row["id"]: row["state"] for row in rows}


async def test_a_checkpoint_from_before_a_start_nothing_fenced_is_not_used_again(
    job_pool, job_store: Storage
):
    """The container runs again under the same fence, and its own checkpoint fails."""
    job, group = await restores.covered(job_pool, job_store)
    receipt = restores.receipt(group, job)

    await _beat(job_store, group, job, running=True, checkpoint=receipt)
    assert await _checkpoint_states(job_pool) == {CHECKPOINT: "superseded"}
    answer = await _beat(job_store, group, job, running=False, checkpoint=receipt)

    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("stopped", None)
    # Held, so the host does not send it on every beat.
    assert answer.checkpoints_held == [CHECKPOINT]


async def test_a_run_nothing_fenced_is_covered_by_its_own_checkpoint(job_pool, job_store: Storage):
    job, group = await restores.covered(job_pool, job_store)
    await _beat(job_store, group, job, running=True, checkpoint=restores.receipt(group, job))

    later = restores.receipt(group, job, checkpoint_id="d" * 32)
    await _beat(job_store, group, job, running=False, checkpoint=later)

    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("stopped", "d" * 32)


async def test_a_checkpoint_first_seen_on_a_running_beat_still_counts(job_pool, job_store: Storage):
    """The container stopped while the host listed it: sampled running, receipt already there."""
    job, group = await _idle_group(job_pool, job_store)
    receipt = restores.receipt(group, job)

    await _beat(job_store, group, job, running=True, checkpoint=receipt)
    assert await _checkpoint_states(job_pool) == {CHECKPOINT: "reported"}
    await _beat(job_store, group, job, running=False, checkpoint=receipt)

    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("stopped", CHECKPOINT)


async def test_a_running_beat_retires_no_checkpoint_of_another_sandbox(
    job_pool, job_store: Storage
):
    job, group = await restores.covered(job_pool, job_store)
    await seed(job_pool, job_store, "asbx_other")
    await _execute(job_pool, "UPDATE agent_sandbox_checkpoints SET sandbox_id = 'asbx_other'")

    await _beat(job_store, group, job, running=True, checkpoint=restores.receipt(group, job))

    assert await _checkpoint_states(job_pool) == {CHECKPOINT: "reported"}


@pytest.mark.parametrize(
    ("counted", "running_carries", "stopped_carries"),
    [(False, False, False), (False, True, True), (True, False, True)],
    ids=["left out", "carried", "counted, carried with the stop"],
)
async def test_a_stop_requested_of_a_running_container_keeps_no_older_restore_point(
    job_pool, job_store: Storage, counted: bool, running_carries: bool, stopped_carries: bool
):
    """A Fork sent again starts the container; a stop is requested before the next beat.

    The host's sandbox manager restarted during the first request, so the
    group has the checkpoint of that run as its restore point. The host leaves
    the receipt out of most beats, since the control plane holds it. The Fork
    counts its start. Where that count is missing, only a running beat shows
    that the container has started again.
    """
    job, group = await restores.settled_stopped_group(job_pool, job_store)
    fork = {"source_job_id": job["id"], "user_id": "user-1", "idempotency_key": "fork-again"}
    first = await job_store.session_fork.prepare_session_fork(**fork)
    assert first is not None
    start = {key: group[key] for key in ("thread_id", "host", "generation")}
    _, first_run = await job_store.sandbox.fence_workspace_start(**start)
    receipt = restores.receipt(group, job, start_seq=first_run)
    await _beat(job_store, group, job, running=False, checkpoint=receipt)
    assert (await _group(job_pool))["restore_checkpoint_id"] == CHECKPOINT
    again = await job_store.session_fork.prepare_session_fork(**fork)
    assert again is not None and again["id"] == first["id"]
    if counted:
        _, second_run = await job_store.sandbox.fence_workspace_start(**start)
        assert second_run > first_run
    assert await job_store.session_fork.claim_session_fork_materialization(
        operation_id=again["id"], coordinator_token="coordinator", lease_seconds=990
    )
    residencies = await job_store.session_fork.establish_session_fork_residencies(
        operation_id=again["id"], coordinator_token="coordinator", ttl_seconds=120
    )
    await materialized(job_store, {**again, "residencies": residencies})
    assert await job_store.session_fork.finalize_session_fork(operation_id=again["id"])
    await _moving_out(job_pool)
    assert (
        await job_store.sandbox.request_move_out_stop(
            sandbox_id=SANDBOX,
            generation=group["generation"],
            container_id="container-aa",
            actor_id="host-move-out",
        )
        == "accepted"
    )

    await _beat(
        job_store, group, job, running=True, checkpoint=receipt if running_carries else None
    )
    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("stopping", None)
    await _beat(
        job_store, group, job, running=False, checkpoint=receipt if stopped_carries else None
    )

    row = await _group(job_pool)
    assert (row["state"], row["restore_checkpoint_id"]) == ("stopped", None)

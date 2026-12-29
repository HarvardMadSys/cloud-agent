"""Real Postgres checks for moving a leaving Host's groups out one at a time."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.support.admin_sandboxes import seed
from tests.support.agent_jobs import (
    create_job as _create_job,
    shared_claim_attestation as _attestation,
)
from tests.support.compute_resources import autoscaling_slot_member
from tests.support.db import settle_task as _settle, waiting_on as _waiting_on
from tests.support.environments import save as _save_environment
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_checkpoints import checkpoint
from tests.support.sandbox_restores import (
    ARCHIVE_HOST as _ARCHIVE_HOST,
    RESTORE_HOST as _RESTORE_HOST,
    claim_on_host as _claim,
    covered as _covered,
    enable_archives as _enable_archives,
    enrol_host as _host,
    receipt as _receipt,
    reserve as _reserve,
    sandbox_fence as _fence,
    settled_stopped_group as _settled_stopped_group,
    state as _state,
)

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.domain.host_pool import SILENT_HOST_HANDOVER_SECONDS
from cloud_agent.ports.errors import StorageConflict
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.settings import number_setting
from cloud_agent.workers import sandbox_deletion

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: The queue age the queue monitor reads and hands the health query.
QUEUE_ALERT_AFTER_S = number_setting("queue_alert_after_s")


async def _moving_out(pool, host: str = "runner-a", allocation_id: str = "leaving") -> None:
    """The hold the compute reconciler sets once the Host's move-out window opens."""
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_allocations (id,name,provider_id,mode) "
            "VALUES ($1,$1,'cloudlab','provision') ON CONFLICT (id) DO NOTHING",
            allocation_id,
        )
        await conn.execute(
            "INSERT INTO agent_host_admission_holds (host,allocation_id,purpose,source_id,scope) "
            "VALUES ($1,$2,'move_out',$2,'all_claims')",
            host,
            allocation_id,
        )


async def _waiting(pool, job_id: str) -> None:
    """The turn has waited longer than the queue alert allows."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '11 minutes' WHERE id = $1",
            job_id,
        )


async def _queue(store: Storage) -> tuple[int, int]:
    health = await store.host_pool.queue_health(
        expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
    )
    return health["queued"], health["unavailable"]


async def test_a_checkpoint_on_a_host_moving_out_hands_its_group_over_at_once(
    job_pool, job_store: Storage
):
    job, group = await _settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await _moving_out(job_pool)

    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )

    # The Host is still enrolled, yet the group is already the checkpoint's.
    assert (await _state(job_pool))["state"] == "cold"
    # Queue health: the Host the group left still serves, but never claims its own cold group.
    await _waiting(job_pool, follow_up["id"])
    assert await _queue(job_store) == (1, 1)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    assert await _queue(job_store) == (1, 0)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    assert claim["thread_sandbox"]["state"] == "restoring"
    assert claim["thread_sandbox"]["host"] == "runner-c"


async def test_the_sweep_stops_an_idle_group_and_hands_it_over_once_covered(
    job_pool, job_store: Storage
):
    job, group = await _settled_stopped_group(job_pool, job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'running', container_id = 'container-aa' "
            "WHERE id = $1",
            group["sandbox_id"],
        )
    assert await job_store.sandbox.sandboxes_moving_out() == []
    await _moving_out(job_pool)

    [row] = await job_store.sandbox.sandboxes_moving_out()
    assert row["sandbox_id"] == group["sandbox_id"]
    assert (
        await job_store.sandbox.request_move_out_stop(
            sandbox_id=row["sandbox_id"],
            generation=row["generation"],
            container_id=row["container_id"],
            actor_id="host-move-out",
        )
        == "accepted"
    )
    stopping = await _state(job_pool)
    assert stopping["state"] == "stopping"
    assert await job_store.sandbox.sandboxes_moving_out() == []

    # The Host confirms the stop, then its final archive reports a
    # checkpoint that arrived before this sweep saw the Host was leaving.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'stopped', stop_requested_at = NULL WHERE id = $1",
            group["sandbox_id"],
        )
        await conn.execute("DELETE FROM agent_host_admission_holds WHERE purpose = 'move_out'")
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )
    assert (await _state(job_pool))["state"] == "stopped"
    await _moving_out(job_pool)

    assert await job_store.sandbox.release_moving_out_groups() == [group["sandbox_id"]]
    assert (await _state(job_pool))["state"] == "cold"


async def test_a_busy_group_on_a_host_moving_out_is_left_running(job_pool, job_store: Storage):
    _, group = await _settled_stopped_group(job_pool, job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'running', container_id = 'container-aa', "
            "active_operation_count = 1 WHERE id = $1",
            group["sandbox_id"],
        )
    await _moving_out(job_pool)

    assert (
        await job_store.sandbox.request_move_out_stop(
            sandbox_id=group["sandbox_id"],
            generation=group["generation"],
            container_id="container-aa",
            actor_id="host-move-out",
        )
        == "busy"
    )
    assert (await _state(job_pool))["state"] == "running"


async def test_a_host_never_restores_its_own_cold_group(job_pool, job_store: Storage):
    """It may still hold the old container under the group's stable name."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "cold"

    # The same name enrolled again, now able to restore, is not a target. The message waits
    # until another host is there.
    await _host(job_store, "runner-a", _RESTORE_HOST)
    assert await _claim(job_store, "runner-a", _RESTORE_HOST) is None

    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]


async def test_a_turn_claimed_before_the_hold_keeps_its_group(job_pool, job_store: Storage):
    """It reserves the group only after its claim; moving the group would end it."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    claim = await _claim(job_store, "runner-a", _ARCHIVE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    await _moving_out(job_pool)

    # Neither a checkpoint arriving now nor the sweep hands the covered group over.
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )
    covered = await _state(job_pool)
    assert covered["state"] == "stopped" and covered["restore_checkpoint_id"] == "c" * 32
    assert await job_store.sandbox.release_moving_out_groups() == []

    assert (await _state(job_pool))["state"] == "stopped"
    reserved = await _reserve(job_store, follow_up, claim, "runner-a")
    assert reserved["host"] == "runner-a"


async def _running(pool, sandbox_id: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'running', container_id = 'container-aa' "
            "WHERE id = $1",
            sandbox_id,
        )


async def test_removing_a_host_moves_its_groups_out_before_revoking_it(
    job_pool, job_store: Storage
):
    job, group = await _settled_stopped_group(job_pool, job_store)
    await _running(job_pool, group["sandbox_id"])
    await _host(job_store, "runner-c", _RESTORE_HOST)

    assert await job_store.host_pool.remove_host(host="runner-a") == "moving_out"

    leaving = await job_store.host_pool.get_host(host="runner-a")
    assert leaving["status"] == "draining" and leaving["enrolled"]
    [row] = await job_store.sandbox.sandboxes_moving_out()
    assert row["sandbox_id"] == group["sandbox_id"]
    assert (
        await job_store.sandbox.request_move_out_stop(
            sandbox_id=row["sandbox_id"],
            generation=row["generation"],
            container_id=row["container_id"],
            actor_id="host-move-out",
        )
        == "accepted"
    )
    # Not revoked while a group is still bound to it.
    assert await job_store.host_pool.finish_host_removals() == []

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'stopped', stop_requested_at = NULL WHERE id = $1",
            group["sandbox_id"],
        )
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )
    assert (await _state(job_pool))["state"] == "cold"

    assert await job_store.host_pool.finish_host_removals() == ["runner-a"]
    assert not (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]


async def test_removing_a_host_whose_groups_cannot_move_needs_consent(job_pool, job_store: Storage):
    """With no other host, a running group would stay on the removed host."""
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _running(job_pool, group["sandbox_id"])

    assert await job_store.host_pool.remove_host(host="runner-a") == "no_move_target"
    assert (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]

    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["host"] == "runner-a"


@pytest.mark.parametrize(
    "other",
    [
        None,
        "status = 'draining'",
        "last_heartbeat_at = NOW() - INTERVAL '5 minutes'",
        """capabilities = '["codex"]'""",
        """runtime_versions = '{"claude-code": "0.0.1"}'""",
        "sandbox_archive_settings_applied_revision = 0",
    ],
    ids=["none", "draining", "silent", "not shared", "older release", "old settings"],
)
async def test_removing_a_host_of_stopped_groups_no_other_restores_needs_consent(
    job_pool, job_store: Storage, other
):
    """They would wait in their checkpoints, and the host could not take them back itself."""
    await _covered(job_pool, job_store)
    if other:
        await _host(job_store, "runner-c", _RESTORE_HOST)
        await job_pool.execute(f"UPDATE agent_runner_hosts SET {other} WHERE host = 'runner-c'")

    assert await job_store.host_pool.remove_host(host="runner-a") == "no_move_target"
    assert (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]
    assert (await _state(job_pool))["state"] == "stopped"

    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "cold"


@pytest.mark.parametrize(
    ("change", "refusal"),
    [
        (
            "UPDATE agent_runner_policy SET sandbox_archive_settings = sandbox_archive_settings "
            """|| '{"checkpoints_enabled": false}'""",
            "checkpoints_off",
        ),
        (
            "UPDATE agent_runner_policy SET sandbox_archive_settings = sandbox_archive_settings "
            """|| '{"enabled": false}'""",
            "checkpoints_off",
        ),
        (
            "UPDATE agent_runner_hosts SET sandbox_archive_settings_applied_revision = 0 "
            "WHERE host = 'runner-a'",
            "settings_not_applied",
        ),
    ],
    ids=["checkpoints off", "archives off", "settings not applied"],
)
async def test_a_removal_names_why_running_groups_cannot_move(
    job_pool, job_store: Storage, change, refusal
):
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _running(job_pool, group["sandbox_id"])
    await _host(job_store, "runner-c", _RESTORE_HOST)
    await job_pool.execute(change)

    assert await job_store.host_pool.remove_host(host="runner-a") == refusal
    assert (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]

    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"


async def test_removing_the_last_host_that_restores_waiting_groups_needs_consent(
    job_pool, job_store: Storage
):
    """Their chats left a host removed before, and this one has no sandbox of its own."""
    await _covered(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    assert (await _state(job_pool))["state"] == "cold"

    # The host it left does not take it back.
    await _host(job_store, "runner-a", _RESTORE_HOST)
    assert await job_store.host_pool.remove_host(host="runner-c") == "no_move_target"
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    await _host(job_store, "runner-d", _RESTORE_HOST)
    assert await job_store.host_pool.remove_host(host="runner-c") == "ok"

    # A host without the runtime of the sandbox loses it nothing.
    await job_pool.execute("UPDATE agent_sandboxes SET execution_profile = 'untrusted-kata-v1'")
    assert await job_store.host_pool.remove_host(host="runner-d") == "ok"


async def test_a_host_without_the_sandbox_runtime_is_no_target(job_pool, job_store: Storage):
    await _covered(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    await job_pool.execute("UPDATE agent_sandboxes SET execution_profile = 'untrusted-kata-v1'")

    assert await job_store.host_pool.remove_host(host="runner-a") == "no_move_target"

    await job_pool.execute(
        "UPDATE agent_runner_hosts SET sandbox_runtime = 'io.containerd.kata.v2' "
        "WHERE host = 'runner-c'"
    )
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"


async def _only_host_dies(pool) -> None:
    await pool.execute(
        "UPDATE agent_runner_hosts SET status = 'offline', "
        "last_heartbeat_at = NOW() - INTERVAL '1 day' WHERE host = 'runner-a'"
    )


async def test_the_chats_of_a_dead_only_host_go_on_on_a_new_one(job_pool, job_store: Storage):
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    await _only_host_dies(job_pool)
    assert await job_store.host_pool.remove_host(host="runner-a") == "no_move_target"

    await _host(job_store, "runner-c", _RESTORE_HOST)

    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]


async def test_a_dead_host_names_the_groups_that_ran_when_it_died(job_pool, job_store: Storage):
    """Another host is there, but these have no checkpoint of their last work."""
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _running(job_pool, group["sandbox_id"])
    await _host(job_store, "runner-c", _RESTORE_HOST)
    await _only_host_dies(job_pool)

    assert await job_store.host_pool.remove_host(host="runner-a") == "cannot_move"
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["host"] == "runner-a"


async def test_putting_a_removed_host_back_to_work_stops_its_move(job_pool, job_store: Storage):
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _running(job_pool, group["sandbox_id"])
    await _host(job_store, "runner-c", _RESTORE_HOST)
    assert await job_store.host_pool.remove_host(host="runner-a") == "moving_out"
    assert len(await job_store.sandbox.sandboxes_moving_out()) == 1

    assert await job_store.host_pool.set_host_status(host="runner-a", status="online") == "ok"

    assert await job_store.sandbox.sandboxes_moving_out() == []
    assert await job_store.host_pool.finish_host_removals() == []
    assert (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]


async def test_removal_counts_a_checkpoint_that_no_longer_covers_its_group(
    job_pool, job_store: Storage
):
    """A checkpoint of a local image moves nothing; revoking would strand the group."""
    _, group = await _covered(job_pool, job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET sandbox_image_digest = 'cloud-agent-sandbox:local' "
            "WHERE id = $1",
            group["sandbox_id"],
        )
        await conn.execute(
            "UPDATE agent_sandbox_checkpoints SET base_image = 'cloud-agent-sandbox:local' "
            "WHERE sandbox_id = $1",
            group["sandbox_id"],
        )
    await _host(job_store, "runner-c", _RESTORE_HOST)

    assert await job_store.host_pool.remove_host(host="runner-a") == "cannot_move"
    assert (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]

    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    state = await _state(job_pool)
    assert state["state"] == "stopped" and state["host"] == "runner-a"


async def test_removal_does_not_wait_for_a_stopped_group_without_a_checkpoint(
    job_pool, job_store: Storage
):
    """Nothing checkpoints a group already stopped, so it would wait forever."""
    await _settled_stopped_group(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)

    assert await job_store.host_pool.remove_host(host="runner-a") == "cannot_move"
    assert await job_store.sandbox.sandboxes_moving_out() == []
    assert (await job_store.host_pool.get_host(host="runner-a"))["status"] != "draining"


async def test_a_checkpoint_failing_during_the_move_holds_the_removal_for_consent(
    job_pool, job_store: Storage
):
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _running(job_pool, group["sandbox_id"])
    await _host(job_store, "runner-c", _RESTORE_HOST)
    assert await job_store.host_pool.remove_host(host="runner-a") == "moving_out"

    # The stop completes, but its checkpoint failed.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'stopped', stop_requested_at = NULL WHERE id = $1",
            group["sandbox_id"],
        )
    assert await job_store.host_pool.finish_host_removals() == []
    hosts, *_ = await job_store.host_pool.runner_pool()
    [leaving] = [row for row in hosts if row["host"] == "runner-a"]
    assert leaving["sandboxes_left"] == 0 and leaving["sandboxes_unmovable"] == 1

    assert await job_store.host_pool.remove_host(host="runner-a") == "cannot_move"
    assert (
        await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "moving_out"
    )
    assert await job_store.host_pool.finish_host_removals() == ["runner-a"]
    assert (await _state(job_pool))["host"] == "runner-a"


async def _run_claimed_turn(
    store: Storage, job: dict, claim: dict, host: str, container_id: str, base_sha: str
) -> None:
    """The claimed turn starts its group, runs and settles; the group stays up."""
    sandbox = await _reserve(store, job, claim, host)
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=host,
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert residency is not None
    fence = _fence(job, claim, sandbox)
    assert await store.sandbox.mark_thread_sandbox_running(
        **fence, container_id=container_id, context_status="restored"
    )
    assert await store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=residency["generation"], job_id=job["id"]
    )
    assert await store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=residency["generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-restore",
        idle_timeout_seconds=15,
        base_sha=base_sha,
    )
    assert await store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )


async def test_a_turn_claimed_before_the_removal_moves_out_the_group_it_starts(
    job_pool, job_store: Storage
):
    """The group's checkpoint covers it now, but the turn starts it before any revocation."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    claim = await _claim(job_store, "runner-a", _ARCHIVE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    await _host(job_store, "runner-c", _RESTORE_HOST)

    removal = await job_store.host_pool.remove_host(host="runner-a")
    await _run_claimed_turn(
        job_store, follow_up, claim, "runner-a", "container-aa", job["base_sha"]
    )

    # The group runs on the host now; revoking it would leave the group there.
    assert await job_store.host_pool.finish_host_removals() == []
    assert removal == "moving_out"
    [row] = await job_store.sandbox.sandboxes_moving_out()
    assert row["sandbox_id"] == "asbx_restore"
    assert (
        await job_store.sandbox.request_move_out_stop(
            sandbox_id=row["sandbox_id"],
            generation=row["generation"],
            container_id=row["container_id"],
            actor_id="host-move-out",
        )
        == "accepted"
    )
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'stopped', stop_requested_at = NULL WHERE id = $1",
            row["sandbox_id"],
        )
    stopped = await job_store.sandbox.thread_sandbox(thread_id=follow_up["thread_id"])
    assert stopped is not None
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a",
        thread_id=follow_up["thread_id"],
        checkpoint=_receipt(stopped, follow_up, checkpoint_id="f" * 32),
    )
    assert (await _state(job_pool))["state"] == "cold"
    assert await job_store.host_pool.finish_host_removals() == ["runner-a"]


async def test_removing_a_host_hands_covered_groups_over_while_an_environment_test_runs(
    job_pool, job_store: Storage, monkeypatch: pytest.MonkeyPatch
):
    """The chat's next message is not held up until the test ends."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    job, group = await _covered(job_pool, job_store)
    environment = await _save_environment(job_store)
    await job_store.environments.create_environment_run(
        "alice",
        repo="org/repo",
        base_sha="a" * 40,
        selection={"environment_id": environment["id"], "environment_id_provided": True},
        key=None,
    )
    run = await job_store.environments.claim_environment_run(
        "runner-a", "runner-a-hash", _attestation()
    )
    assert run is not None
    await _host(job_store, "runner-c", _RESTORE_HOST)

    assert await job_store.host_pool.remove_host(host="runner-a") == "moving_out"
    assert await job_store.sandbox.release_moving_out_groups() == [group["sandbox_id"]]

    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    # The host still finishes the test before it is revoked.
    assert await job_store.host_pool.finish_host_removals() == []
    assert await job_store.environments.update_environment_run(
        run["id"],
        "runner-a",
        run["lease_generation"],
        {"state": "succeeded", "cleanup_complete": True},
    )
    assert await job_store.host_pool.finish_host_removals() == ["runner-a"]


async def test_removing_a_host_while_it_restores_a_group_moves_that_group_out(
    job_pool, job_store: Storage
):
    """A restoring group is not counted, yet it runs on the host once its turn ends."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    assert (await _state(job_pool))["state"] == "restoring"
    await _host(job_store, "runner-d", _RESTORE_HOST)

    removal = await job_store.host_pool.remove_host(host="runner-c")
    await _run_claimed_turn(job_store, follow_up, claim, "runner-c", "container-c", job["base_sha"])

    restored = await _state(job_pool)
    assert restored["state"] == "running" and restored["host"] == "runner-c"
    # Revoking runner-c now would leave the restored group on it.
    assert await job_store.host_pool.finish_host_removals() == []
    assert removal == "moving_out"
    [row] = await job_store.sandbox.sandboxes_moving_out()
    assert row["sandbox_id"] == "asbx_restore" and row["host"] == "runner-c"


async def test_a_group_whose_container_was_never_created_does_not_hold_the_removal(
    job_pool, job_store: Storage
):
    """Nothing can stop it into a checkpoint, so a move would wait for it forever."""
    await _enable_archives(job_store)
    await _host(job_store, "runner-a", _ARCHIVE_HOST)
    job = await _create_job(job_store)
    claim = await _claim(job_store, "runner-a", _ARCHIVE_HOST)
    assert claim is not None and claim["id"] == job["id"]
    sandbox = await _reserve(job_store, job, claim, "runner-a")
    # Docker never created the container: the first turn gives up before
    # admission, as the runner does when its image cannot be pulled.
    abandoned = await job_store.sandbox.abandon_thread_sandbox(
        **_fence(job, claim, sandbox),
        lost=False,
        detail="image pull failed",
        idle_timeout_seconds=15,
    )
    assert abandoned is not None and abandoned["state"] == "provisioning"
    assert abandoned["container_id"] is None
    assert await job_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="failed",
    )
    await _host(job_store, "runner-c", _RESTORE_HOST)

    removal = await job_store.host_pool.remove_host(host="runner-a")

    # The sweep has nothing it could stop, so a move would never end.
    assert await job_store.sandbox.sandboxes_moving_out() == []
    assert removal == "cannot_move"
    hosts, *_ = await job_store.host_pool.runner_pool()
    [kept] = [row for row in hosts if row["host"] == "runner-a"]
    assert kept["sandboxes_left"] == 0 and kept["sandboxes_unmovable"] == 1
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert not (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]


async def _on_machine(pool, allocation_id: str, *, observed_state: str = "ready") -> None:
    """Bind ``runner-a`` to one provider machine in ``observed_state``."""
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_allocations (id,name,provider_id,mode,observed_state) "
            "VALUES ($1,$1,'cloudlab','provision',$2)",
            allocation_id,
            observed_state,
        )
        await conn.execute(
            "INSERT INTO agent_compute_nodes "
            "(id,allocation_id,provider_node_id,instance_identity,name) "
            "VALUES ($1 || '-node',$1,'node0',$1 || ':node0',$1)",
            allocation_id,
        )
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id=$1 || '-node' WHERE host='runner-a'",
            allocation_id,
        )


async def _silent(pool, host: str = "runner-a", minutes: int = 20) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts "
            "SET last_heartbeat_at = NOW() - make_interval(mins => $2) WHERE host = $1",
            host,
            minutes,
        )


async def test_a_reclaimed_machines_uncovered_group_is_lost_once_its_host_is_silent(
    job_pool, job_store: Storage
):
    """Its only Docker copy is gone; its queued turns get an answer instead of waiting."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await _on_machine(job_pool, "ended", observed_state="terminated")
    repo = job_store.compute_resources

    # The Host still beat moments ago: the attempt reaper and the Host itself go first.
    assert await repo.lose_reclaimed_groups(allocation_id="ended", quiet_seconds=600) == []
    assert (await _state(job_pool))["state"] == "stopped"

    await _silent(job_pool)
    assert await repo.lose_reclaimed_groups(allocation_id="ended", quiet_seconds=600) == [
        group["sandbox_id"]
    ]
    assert (await _state(job_pool))["state"] == "lost"
    async with job_pool.acquire() as conn:
        member = await conn.fetchrow(
            "SELECT context_status, native_state FROM agent_thread_sandbox_memberships "
            "WHERE thread_id = $1",
            job["thread_id"],
        )
        queued = await conn.fetchrow(
            "SELECT state, detail FROM agent_jobs WHERE id = $1", follow_up["id"]
        )
        event = await conn.fetchrow(
            "SELECT event_type, from_state, to_state, details FROM agent_sandbox_events "
            "WHERE sandbox_id = $1 ORDER BY id DESC LIMIT 1",
            group["sandbox_id"],
        )
    assert (member["context_status"], member["native_state"]) == ("lost", "lost")
    assert queued["state"] == "failed"
    assert "reclaimed by its provider" in queued["detail"]
    assert (event["event_type"], event["from_state"], event["to_state"]) == (
        "server_reclaimed",
        "stopped",
        "lost",
    )
    # Once lost, a later pass changes nothing.
    assert await repo.lose_reclaimed_groups(allocation_id="ended", quiet_seconds=600) == []


async def test_a_reclaimed_machines_covered_group_moves_instead_of_being_lost(
    job_pool, job_store: Storage
):
    """Its lease ran out with groups still on it; they need not stay there."""
    await _covered(job_pool, job_store)
    await _on_machine(job_pool, "ended")
    await job_store.compute_resources.observe_allocation(
        allocation_id="ended", observation={"observed_state": "terminated"}
    )
    assert (await _state(job_pool))["state"] == "cold"
    # The Host row, its credential and any deployment fence stay for removal.
    assert (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]
    await _silent(job_pool)

    assert (
        await job_store.compute_resources.lose_reclaimed_groups(
            allocation_id="ended", quiet_seconds=600
        )
        == []
    )
    assert (await _state(job_pool))["state"] == "cold"


async def _ended_before_its_checkpoint(pool, store: Storage) -> tuple[dict, dict]:
    """A stopped group whose machine was observed gone before its checkpoint was recorded."""
    job, group = await _settled_stopped_group(pool, store)
    await _on_machine(pool, "ended")
    await store.compute_resources.observe_allocation(
        allocation_id="ended", observation={"observed_state": "terminated"}
    )
    assert (await _state(pool))["state"] == "stopped"
    return job, group


@pytest.mark.parametrize("silent_minutes", [0, 20])
async def test_a_checkpoint_recorded_after_its_machines_end_still_moves_the_group(
    job_pool, job_store: Storage, silent_minutes
):
    job, group = await _ended_before_its_checkpoint(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )
    await _silent(job_pool, minutes=silent_minutes)

    lost = await job_store.compute_resources.lose_reclaimed_groups(
        allocation_id="ended", quiet_seconds=600
    )

    assert lost == []
    assert (await _state(job_pool))["state"] == "cold"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    assert claim["thread_sandbox"]["state"] == "restoring"
    assert claim["thread_sandbox"]["host"] == "runner-c"


async def test_a_checkpoint_committed_while_the_pass_waits_for_its_group_still_moves_it(
    job_pool, job_store: Storage
):
    await _covered(job_pool, job_store)
    await _on_machine(job_pool, "ended", observed_state="terminated")
    await _silent(job_pool)
    async with job_pool.acquire() as conn:
        recorded = await conn.fetchval("SELECT to_jsonb(c) FROM agent_sandbox_checkpoints c")
        await conn.execute("UPDATE agent_sandboxes SET restore_checkpoint_id = NULL")
        await conn.execute("DELETE FROM agent_sandbox_checkpoints")
    giving_up = None
    async with job_pool.acquire() as recorder:
        try:
            async with recorder.transaction():
                # As ``record_sandbox_checkpoint`` writes them: the group is locked first.
                await recorder.execute("SELECT id FROM agent_sandboxes FOR UPDATE")
                await recorder.execute(
                    "INSERT INTO agent_sandbox_checkpoints SELECT * FROM "
                    "jsonb_populate_record(NULL::agent_sandbox_checkpoints, $1::jsonb)",
                    recorded,
                )
                await recorder.execute(
                    "UPDATE agent_sandboxes SET restore_checkpoint_id = $1", "c" * 32
                )
                giving_up = asyncio.create_task(
                    job_store.compute_resources.lose_reclaimed_groups(
                        allocation_id="ended", quiet_seconds=600
                    )
                )
                await _waiting_on(job_pool, await recorder.fetchval("SELECT pg_backend_pid()"))
            assert await asyncio.wait_for(giving_up, timeout=10) == []
        finally:
            await _settle(giving_up)

    assert (await _state(job_pool))["state"] == "cold"


async def test_a_turn_still_running_keeps_a_covered_group_on_its_ended_machine(
    job_pool, job_store: Storage
):
    """The Host may have claimed it before the end: the attempt reaper goes first."""
    job, _ = await _covered(job_pool, job_store)
    await _on_machine(job_pool, "ended", observed_state="terminated")
    await _silent(job_pool)
    repo = job_store.compute_resources
    for turn, group in (("running", "stopped"), ("succeeded", "cold")):
        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = $2 WHERE id = $1", job["id"], turn)
        assert await repo.lose_reclaimed_groups(allocation_id="ended", quiet_seconds=600) == []
        assert (await _state(job_pool))["state"] == group


async def test_a_checkpoint_that_misses_the_last_turn_does_not_save_a_reclaimed_group(
    job_pool, job_store: Storage
):
    job, group = await _ended_before_its_checkpoint(job_pool, job_store)
    receipt = _receipt(group, job)
    receipt["members"][0]["last_settled_job_id"] = "an-earlier-turn"
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=receipt
    )
    await _silent(job_pool)

    assert await job_store.compute_resources.lose_reclaimed_groups(
        allocation_id="ended", quiet_seconds=600
    ) == [group["sandbox_id"]]
    assert (await _state(job_pool))["state"] == "lost"


async def test_a_claim_of_a_reclaimed_machines_group_wins_over_giving_it_up(
    job_pool, job_store: Storage
):
    """The pass takes the group first, but the claim already holds the queued turn."""
    job, group = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    # The checkpoint came after the machine's end was observed: the group was not handed over.
    await _on_machine(job_pool, "ended", observed_state="terminated")
    await _silent(job_pool, minutes=SILENT_HOST_HANDOVER_SECONDS // 60 + 1)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    giving_up = claim = None
    async with job_pool.acquire() as blocker:
        try:
            async with blocker.transaction():
                await blocker.execute(
                    "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE", group["sandbox_id"]
                )
                giving_up = asyncio.create_task(
                    job_store.compute_resources.lose_reclaimed_groups(
                        allocation_id="ended", quiet_seconds=600
                    )
                )
                waiting = await _waiting_on(
                    job_pool, await blocker.fetchval("SELECT pg_backend_pid()")
                )
                # The claim holds the turn, and waits for the conversation and then the group.
                claim = asyncio.create_task(_claim(job_store, "runner-c", _RESTORE_HOST))
                await _waiting_on(job_pool, waiting)
            assert await asyncio.wait_for(giving_up, timeout=10) == []
            claimed = await asyncio.wait_for(claim, timeout=10)
        finally:
            await _settle(giving_up)
            await _settle(claim)

    assert claimed is not None and claimed["id"] == follow_up["id"]
    current = await _state(job_pool)
    assert (current["state"], current["host"]) == ("restoring", "runner-c")


async def test_a_running_machine_or_a_turn_in_flight_keeps_its_group(job_pool, job_store: Storage):
    job, _ = await _settled_stopped_group(job_pool, job_store)
    await _on_machine(job_pool, "running")
    await _silent(job_pool)
    repo = job_store.compute_resources

    # The provider still runs the machine.
    assert await repo.lose_reclaimed_groups(allocation_id="running", quiet_seconds=600) == []
    assert (await _state(job_pool))["state"] == "stopped"

    # The machine is gone, but a turn is in flight: the attempt reaper goes first.
    await _on_machine(job_pool, "ended", observed_state="terminated")
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", job["id"])
    assert await repo.lose_reclaimed_groups(allocation_id="ended", quiet_seconds=600) == []
    assert (await _state(job_pool))["state"] == "stopped"


async def _untrusted(pool, sandbox_id: str = "asbx_restore") -> None:
    """The group and its chats run ``untrusted-kata-v1``, the deployed default."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET execution_profile = 'untrusted-kata-v1' WHERE id IN ("
            "SELECT thread_id FROM agent_thread_sandbox_memberships WHERE sandbox_id = $1)",
            sandbox_id,
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET execution_profile = 'untrusted-kata-v1' WHERE id = $1",
            sandbox_id,
        )


async def _kata(store: Storage, host: str) -> None:
    """The host's runner reports the Kata runtime, the only one an untrusted chat runs on."""
    assert await store.host_pool.record_host_heartbeat(
        host=host,
        credential_hash=f"{host}-hash",
        sandbox_runtime=KATA_RUNTIME,
        sandbox_archive_settings_applied_revision=1,
    )


async def test_a_removal_does_not_move_an_untrusted_group_to_a_host_without_kata(
    job_pool, job_store: Storage
):
    """Its next turn is claimed only under Kata, so a runc Host would never restore it."""
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _untrusted(job_pool)
    await _running(job_pool, group["sandbox_id"])
    await _host(job_store, "runner-c", _RESTORE_HOST)

    assert await job_store.host_pool.remove_host(host="runner-a") == "no_move_target"
    assert (await job_store.host_pool.get_host(host="runner-a"))["status"] == "online"

    await _kata(job_store, "runner-c")
    assert await job_store.host_pool.remove_host(host="runner-a") == "moving_out"


async def test_a_lease_move_out_needs_a_host_that_runs_its_untrusted_groups(
    job_pool, job_store: Storage
):
    """The move-out report names why groups would stay."""
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _on_machine(job_pool, "leaving")
    repo = job_store.compute_resources

    # No other host could restore its groups.
    report = await repo.move_out_report(allocation_id="leaving")
    assert report == {
        "moving": False,
        "blocker": "no_restore_target",
        "unmoved": 1,
        "unmovable": 1,
    }

    await _host(job_store, "runner-c", _RESTORE_HOST)
    report = await repo.move_out_report(allocation_id="leaving")
    # The move can start, but this stopped group has no checkpoint to move with.
    assert (report["blocker"], report["unmoved"], report["unmovable"]) == (None, 1, 1)

    await _untrusted(job_pool)
    await _running(job_pool, group["sandbox_id"])
    # Holding every claim now would only strand the chat: nothing could restore it.
    assert await repo.set_move_out_hold(allocation_id="leaving", due=True) is False
    assert (await repo.move_out_report(allocation_id="leaving"))["blocker"] == "no_restore_target"

    await _kata(job_store, "runner-c")
    assert await repo.set_move_out_hold(allocation_id="leaving", due=True) is True


async def _deletion_failed(store: Storage, sandbox_id: str = "asbx_restore") -> None:
    """An administrator's deletion fails before its archive; the group serves its chats on."""
    detail = await store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None
    assert (
        await store.sandbox.request_admin_delete(
            sandbox_id=sandbox_id,
            generation=detail.sandbox.generation,
            container_id=detail.sandbox.container_id,
            last_activity_at=detail.sandbox.last_activity_at,
            actor_id="admin:operator",
            admin_ip="127.0.0.1",
        )
        == "accepted"
    )
    claim = await store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
    assert claim is not None
    assert await store.sandbox.fail_admin_sandbox_deletion(
        sandbox_id=sandbox_id,
        request_id=claim["deletion_request_id"],
        claim_token=claim["deletion_claim_token"],
        generation=claim["generation"],
        container_id=claim["container_id"],
        error="The archive was refused before deletion.",
    )
    detail = await store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None and detail.sandbox.deletion_state == "failed"


async def test_a_removed_hosts_covered_group_whose_deletion_failed_is_handed_over(
    job_pool, job_store: Storage
):
    """The claim still serves such a group, so its checkpoint must still move it."""
    job, _ = await _covered(job_pool, job_store)
    await _deletion_failed(job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None

    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"

    assert (await _state(job_pool))["state"] == "cold"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]


async def test_a_removal_moves_out_a_running_group_whose_deletion_failed(
    job_pool, job_store: Storage
):
    _, group = await _settled_stopped_group(job_pool, job_store)
    await _deletion_failed(job_store)
    await _running(job_pool, group["sandbox_id"])
    await _host(job_store, "runner-c", _RESTORE_HOST)

    # Revoked at once, the host would keep the group and its chat would wait for good.
    assert await job_store.host_pool.remove_host(host="runner-a") == "moving_out"
    [row] = await job_store.sandbox.sandboxes_moving_out()
    assert row["sandbox_id"] == group["sandbox_id"]
    assert (
        await job_store.sandbox.request_move_out_stop(
            sandbox_id=row["sandbox_id"],
            generation=row["generation"],
            container_id=row["container_id"],
            actor_id="host-move-out",
        )
        == "accepted"
    )


async def test_a_reclaimed_machine_loses_a_group_whose_deletion_failed(
    job_pool, job_store: Storage
):
    job, group = await _settled_stopped_group(job_pool, job_store)
    await _deletion_failed(job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await _on_machine(job_pool, "ended", observed_state="terminated")
    await _silent(job_pool)

    assert await job_store.compute_resources.lose_reclaimed_groups(
        allocation_id="ended", quiet_seconds=600
    ) == [group["sandbox_id"]]
    async with job_pool.acquire() as conn:
        queued = await conn.fetchval("SELECT state FROM agent_jobs WHERE id = $1", follow_up["id"])
    assert queued == "failed"


async def _request_discard(store: Storage, sandbox_id: str = "asbx_restore") -> None:
    """An administrator deletes the stopped group without an S3 archive."""
    detail = await store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None
    assert (
        await store.sandbox.request_admin_delete(
            sandbox_id=sandbox_id,
            generation=detail.sandbox.generation,
            container_id=detail.sandbox.container_id,
            last_activity_at=detail.sandbox.last_activity_at,
            actor_id="admin:operator",
            admin_ip="127.0.0.1",
            discard=True,
        )
        == "accepted"
    )


def _unreachable_sandbox_manager(monkeypatch) -> AsyncMock:
    """Every call to the owning host's sandbox manager fails to connect."""
    failure = SandboxManagerError(503, "The shared chat supervisor is temporarily unavailable.")
    failure.__cause__ = httpx.ConnectError("connection refused")
    discard = AsyncMock(side_effect=failure)
    monkeypatch.setattr(
        sandbox_deletion,
        "sandbox_manager_for_host",
        lambda _host: SimpleNamespace(discard_sandbox_deletion=discard),
    )
    return discard


async def _deletion(pool, sandbox_id: str = "asbx_restore") -> dict:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, deletion_state, deletion_error FROM agent_sandboxes WHERE id = $1",
            sandbox_id,
        )
    assert row is not None
    return dict(row)


async def _due_again(pool, sandbox_id: str = "asbx_restore") -> None:
    """The minute a failed deletion attempt waits before its retry has passed."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_retry_at = NOW() WHERE id = $1", sandbox_id
        )


async def test_a_reclaimed_machine_finishes_a_pending_discard_without_its_host(
    job_pool, job_store: Storage, monkeypatch
):
    """The container went with the machine; the host the discard waits for never answers."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await _request_discard(job_store)
    discard = _unreachable_sandbox_manager(monkeypatch)
    await _on_machine(job_pool, "ended", observed_state="terminated")

    # The Host beat moments ago and may still hold the container: wait for it.
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _deletion(job_pool))["deletion_state"] == "pending"
    discard.assert_awaited_once()

    await _silent(job_pool)
    await _due_again(job_pool)
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)

    deletion = await _deletion(job_pool)
    assert (deletion["state"], deletion["deletion_state"]) == ("lost", "deleted")
    assert deletion["deletion_error"] is None
    discard.assert_awaited_once()
    async with job_pool.acquire() as conn:
        member = await conn.fetchrow(
            "SELECT context_status, native_state FROM agent_thread_sandbox_memberships "
            "WHERE thread_id = $1",
            job["thread_id"],
        )
        queued = await conn.fetchval("SELECT state FROM agent_jobs WHERE id = $1", follow_up["id"])
        event = await conn.fetchrow(
            "SELECT from_state, to_state, details->>'host_reclaimed' AS reclaimed "
            "FROM agent_sandbox_events WHERE sandbox_id = $1 AND event_type = 'deletion_completed'",
            group["sandbox_id"],
        )
        audit = await conn.fetchrow(
            "SELECT outcome, details->>'host_reclaimed' AS reclaimed "
            "FROM agent_admin_audit_outcomes ORDER BY created_at DESC LIMIT 1"
        )
    assert (member["context_status"], member["native_state"]) == ("lost", "lost")
    assert queued == "failed"
    assert dict(event) == {"from_state": "pending", "to_state": "deleted", "reclaimed": "true"}
    # The worker's result is reported against the administrator's request.
    assert dict(audit) == {"outcome": "applied", "reclaimed": "true"}
    # Nothing is left for the reclaimed machine's own pass.
    assert (
        await job_store.compute_resources.lose_reclaimed_groups(
            allocation_id="ended", quiet_seconds=600
        )
        == []
    )


async def test_a_discard_on_a_machine_its_provider_still_runs_keeps_waiting_for_its_host(
    job_pool, job_store: Storage, monkeypatch
):
    """A silent Host on a live machine may still hold the container and return."""
    await _settled_stopped_group(job_pool, job_store)
    await _request_discard(job_store)
    discard = _unreachable_sandbox_manager(monkeypatch)
    await _on_machine(job_pool, "running")
    await _silent(job_pool)

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)

    deletion = await _deletion(job_pool)
    assert (deletion["state"], deletion["deletion_state"]) == ("stopped", "pending")
    discard.assert_awaited_once()
    # The page shows what the deletion is waiting for, and what ends the wait.
    assert deletion["deletion_error"] == (
        "Container removal without an archive could not be confirmed. "
        "The owning host is offline, and only it can remove the container: "
        "deletion finishes when the host reconnects, "
        "or without it once its provider confirms the machine is gone. "
        "Deletion will be retried."
    )


async def test_a_discard_on_a_removed_host_says_it_waits_for_that_host(
    job_pool, job_store: Storage, monkeypatch
):
    """A removed Host keeps its machine; enrolled again, it removes the container."""
    await _settled_stopped_group(job_pool, job_store)
    await _request_discard(job_store)
    _unreachable_sandbox_manager(monkeypatch)
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)

    deletion = await _deletion(job_pool)
    assert (deletion["state"], deletion["deletion_state"]) == ("stopped", "pending")
    assert deletion["deletion_error"] == (
        "Container removal without an archive could not be confirmed. "
        "The owning host was removed from the pool, and only it can remove the container: "
        "deletion finishes if that host is enrolled again. Deletion will be retried."
    )


async def test_queue_health_lets_any_restore_host_take_a_removed_hosts_cold_group(
    job_pool, job_store: Storage
):
    """The Host it left is gone, which strands nothing while another can restore it."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "cold"
    await _waiting(job_pool, follow_up["id"])

    assert await _queue(job_store) == (1, 1)

    await _host(job_store, "runner-c", _RESTORE_HOST)
    assert await _queue(job_store) == (1, 0)


@pytest.mark.parametrize("handed_over", [True, False])
async def test_a_handed_over_group_no_longer_holds_its_last_host(
    job_pool, job_store: Storage, handed_over: bool
):
    """A move-out called off leaves the Host in the pool, with only the name of the group."""
    pool_repo = job_store.compute_resources
    allocation_id, _ = await autoscaling_slot_member(
        job_pool, job_store, job_store.host_pool, name="left"
    )
    await seed(job_pool, job_store, "asbx_left", state="stopped", host="left")
    receipt = checkpoint("asbx_left")
    await job_pool.execute(
        """INSERT INTO agent_sandbox_checkpoints
           (id,sandbox_id,generation,host,container_id,base_image,runtime_id,object_key,sha256,
            size_bytes,new_layer_bytes,layer_count,format_version,captured_at)
           VALUES ($1,'asbx_left',1,'left',$2,$3,'claude-code',$4,$5,1,1,1,1,NOW())""",
        receipt["checkpoint_id"],
        receipt["container_id"],
        receipt["base_image"],
        receipt["object_key"],
        receipt["sha256"],
    )
    if handed_over:
        await job_pool.execute(
            "UPDATE agent_sandboxes SET state='cold',restore_checkpoint_id=$1 WHERE id='asbx_left'",
            receipt["checkpoint_id"],
        )
    await job_pool.execute("UPDATE agent_cloudlab_autoscaling_policy SET scale_down_enabled=TRUE")

    observation = await job_store.host_pool.autoscaling_observation(expected_deployment_sha="")
    allocation = await pool_repo.get_allocation(allocation_id)
    inventory = await pool_repo.server_inventory()
    held = 0 if handed_over else 1
    assert [
        host["retained_groups"]
        for hosts in (
            observation["hosts"],
            allocation["hosts"],
            inventory["hosts"],
            inventory["allocations"][0]["hosts"],
        )
        for host in hosts
    ] == [held] * 4
    _, _, _, owners = await job_store.host_pool.deployment_runner_pool()
    assert owners == (set() if handed_over else {"left"})

    retire = pool_repo.queue_autoscale_retire(
        expected_revision=0,
        expected_generation=0,
        allocation_id=allocation_id,
        request_id="scale-down",
        fingerprint="scale-down",
        parameters={"allocation_id": allocation_id},
        requested_by="system:cloudlab-autoscaler",
        decision={"action": "scale_down_idle", "allocation_id": allocation_id},
        cooldown_seconds=60,
    )
    if handed_over:
        assert (await retire)["operation"]["kind"] == "retire"
    else:
        with pytest.raises(StorageConflict, match="autoscaling_member_not_idle"):
            await retire

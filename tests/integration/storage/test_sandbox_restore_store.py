"""Real Postgres checks for moving a stopped group to another host."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import (
    create_job as _create_job,
)
from tests.support.archive_policy import hooked_supervisor
from tests.support.db import waiting_on as _waiting_on
from tests.support.follow_ups import append_follow_up
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.sandbox_restores import (
    ARCHIVE_HOST as _ARCHIVE_HOST,
    BASE as _BASE,
    RESTORE_HOST as _RESTORE_HOST,
    ROW_NOT_SHARED_LIVE as _ROW_NOT_SHARED_LIVE,
    age_restore_failure as _age_restore_failure,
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
from tests.support.session_forks import refused_fork
from tests.support.session_requests import REGISTERED
from tests.unit.test_sandbox_restore import _RestoringManager

from cloud_agent.api.errors import as_http_exception
from cloud_agent.application.workspace.chat_workspace import ChatWorkspace, registered_host
from cloud_agent.application.workspace.workspace_repositories import every_repository
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.sandbox_group import (
    SandboxMemberRow,
    SandboxRestoreRow,
    ThreadSandboxRow,
)
from cloud_agent.domain.session_fork import ForkRefused
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas.goals import GoalInput
from cloud_agent.storage._sql.compute_admission import host_compute_admission
from cloud_agent_host.archive.sandbox_checkpoints import CheckpointRestore
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_shared.contract.manager_sessions import REGISTER_GROUP
from cloud_agent_shared.sandbox_manager_wire import member_manifest
from cloud_agent_shared.sandbox_restore import (
    INVALID_REPORTS_OF_ONE_HOST,
    RESTORE_RETRY_DELAYS_S,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.storage.assembly import Storage
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionLease

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _count_start(store: Storage, job: dict) -> tuple[str, int | None] | None:
    """Fence a request that is about to go to ``runner-a``, which holds the first generation."""
    return await store.sandbox.fence_workspace_start(
        thread_id=job["thread_id"], host="runner-a", generation=1
    )


async def test_a_removed_hosts_covered_group_is_restored_on_another_host(
    job_pool, job_store: Storage
):
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None

    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "cold"

    # A host whose own row does not say it is shared-live never takes the group.
    await _host(job_store, "runner-b", _ROW_NOT_SHARED_LIVE)
    assert await _claim(job_store, "runner-b", _ARCHIVE_HOST) is None

    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    carried = claim["thread_sandbox"]
    assert carried["state"] == "restoring"
    assert carried["host"] == "runner-c"
    assert carried["generation"] == 2
    assert carried["container_id"] is None
    assert carried["restore"]["checkpoint_id"] == "c" * 32
    assert carried["restore"]["base_image"] == _BASE
    assert carried["restore"]["sha256"] == "e" * 64
    assert (await _state(job_pool))["restore_attempt_id"] == claim["attempt_id"]

    reserved = await _reserve(job_store, follow_up, claim, "runner-c")
    assert reserved["state"] == "restoring"
    assert reserved["restore"]["checkpoint_id"] == "c" * 32
    # The row holds exactly the keys its type names, its checkpoint's and its peers' too.
    assert set(reserved) == ThreadSandboxRow.__required_keys__
    assert set(reserved["restore"]) == SandboxRestoreRow.__required_keys__
    assert reserved["group_members"]
    for member in reserved["group_members"]:
        assert set(member) == SandboxMemberRow.__required_keys__
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )

    restored = await _state(job_pool)
    assert restored == {
        "state": "running",
        "host": "runner-c",
        "generation": 2,
        "container_id": "container-c",
        "restore_checkpoint_id": None,
        "restore_attempts": 0,
        "restore_attempt_id": None,
    }
    async with job_pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT state FROM agent_sandbox_checkpoints WHERE id = $1", "c" * 32
            )
            == "verified"
        )

    # A workspace request, a capture or a base import may name a turn that
    # ran before the move, such as a sibling chat's latest one. Its attempt's
    # host no longer holds the group; the request must reach the group itself.
    for named in (job["id"], follow_up["id"]):
        owner = await job_store.host_pool.host_for_job(job_id=named)
        assert owner is not None
        assert owner["host"] == "runner-c"
        assert owner["status"] == "online"


async def _expiring_host(store: Storage, host: str, capabilities: list[str]) -> None:
    """A restore-capable Host on a managed machine whose lease ends in 20 minutes."""
    repo = store.compute_resources
    request = f"allocation-{host}"
    op = await repo.create_allocation_operation(
        request_id=request,
        fingerprint=request,
        kind="acquire",
        allocation={
            "name": host,
            "provider_id": "cloudlab",
            "mode": "attach",
            "management_mode": "manage",
            "lease_managed": True,
            "release_supported": True,
        },
        parameters={},
        requested_by="admin",
    )
    claimed = await repo.claim_operation(worker_id="fixture")
    assert claimed is not None and claimed["id"] == op["id"]
    await repo.observe_allocation(
        allocation_id=op["allocation_id"],
        observation={
            "external_id": request,
            "observed_state": "ready",
            "expiration_known": True,
            # Inside the default 30 minutes before expiry in which a machine
            # takes no new group, but still claims follow-ups of its own.
            "expires_at": datetime.now(UTC) + timedelta(minutes=20),
            "scope_complete": True,
            "nodes": [{"provider_node_id": "node-1", "instance_identity": request, "name": host}],
        },
    )
    (node,) = (await repo.get_allocation(op["allocation_id"]))["nodes"]
    await repo.prepare_bootstrap_binding(node_id=node["id"], host=host, operation_id=op["id"])
    await _host(store, host, capabilities)
    assert await repo.clear_bootstrap_hold(node_id=node["id"], host=host, operation_id=op["id"])
    assert await repo.finish_operation(
        operation_id=op["id"],
        generation=claimed["generation"],
        worker_id="fixture",
        state="succeeded",
        step="ready",
    )


async def test_a_host_that_may_take_no_new_group_does_not_restore_one(job_pool, job_store: Storage):
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"

    # Restoring creates the group's only container on the claiming machine.
    # One about to expire would take the chat down with it.
    await _expiring_host(job_store, "runner-c", _RESTORE_HOST)
    async with job_pool.acquire() as conn:
        assert await host_compute_admission(conn, "runner-c") == (False, True)
    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None
    assert (await _state(job_pool))["state"] == "cold"

    await _host(job_store, "runner-d", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-d", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    assert claim["thread_sandbox"]["host"] == "runner-d"


async def test_a_stale_host_cannot_touch_a_rehomed_group(job_pool, job_store: Storage):
    job, group = await _covered(job_pool, job_store)
    await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue")
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is not None

    # The old host's view of generation 1 changes nothing, running or not.
    for running in (True, False):
        assert (
            await job_store.sandbox.reconcile_thread_sandbox_observation(
                thread_id=job["thread_id"],
                host="runner-a",
                sandbox_id=group["sandbox_id"],
                container_id="container-aa",
                sandbox_generation=1,
                running=running,
            )
            is None
        )
    assert not await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a",
        thread_id=job["thread_id"],
        checkpoint=_receipt(group, job, checkpoint_id="f" * 32),
    )
    # Nor does the new host's container before the restore confirms it.
    assert (
        await job_store.sandbox.reconcile_thread_sandbox_observation(
            thread_id=job["thread_id"],
            host="runner-c",
            sandbox_id=group["sandbox_id"],
            container_id="container-early",
            sandbox_generation=2,
            running=True,
        )
        is None
    )
    current = await _state(job_pool)
    assert current["state"] == "restoring"
    assert current["container_id"] is None


async def test_a_group_its_restores_lost_fails_every_chats_queued_turns(
    job_pool, job_store: Storage
):
    """A Fork sibling waiting in the group gets an answer when the group is lost.

    The release that ran out the group's attempts failed the queued turns of
    its own chat only. A sibling's turn queued behind a turn that did not
    succeed -- one its owner stopped, say -- could never be claimed again and
    was never failed either: it stayed queued for good.
    """
    job, _ = await _covered(job_pool, job_store)
    sibling = await _create_job(job_store, task_prompt="the sibling chat")
    assert await job_store.attempt_commands.request_cancel(job_id=sibling["id"]) == "cancelled"
    async with job_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_thread_sandbox_memberships "
            "(thread_id, user_id, sandbox_id, resident_slot_id) VALUES ($1, $2, $3, 1)",
            sibling["thread_id"],
            sibling["user_id"],
            "asbx_restore",
        )
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "cold"
    waiting = await append_follow_up(
        job_pool, parent_job_id=sibling["id"], user_id="user-1", prompt="try the sibling again"
    )
    assert waiting is not None and waiting.get("error") is None
    await _host(job_store, "runner-c", _RESTORE_HOST)

    for attempt in range(1, INVALID_REPORTS_OF_ONE_HOST + 1):
        claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
        assert claim is not None and claim["id"] == follow_up["id"]
        assert await job_store.attempt_commands.release_claim(
            job_id=follow_up["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            reason="sandbox_checkpoint_invalid",
            retry_after_seconds=0,
        )
        if attempt < INVALID_REPORTS_OF_ONE_HOST:
            await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[attempt - 1])
    assert (await _state(job_pool))["state"] == "lost"
    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None

    # The sweep every reaper pass runs answers what can never be claimed.
    await job_store.attempt_commands.sweep_queued_follow_ups()
    answered = await job_store.conversation_queries.get_job(waiting["id"])
    assert answered is not None and answered["state"] == "failed"
    assert "sandbox" in answered["detail"]


async def test_a_goal_round_its_last_restore_failed_under_pauses_its_goal(
    job_pool, job_store: Storage
):
    """The release that runs out the group's restores stops the goal it failed.

    The round the release put back was failed with the group, and its goal was
    left active with nothing to run, until the stall sweep paused it fifteen
    minutes later as a scheduling failure nobody could explain. The reaper,
    running out the same attempts, pauses at once.
    """
    job, _ = await _covered(job_pool, job_store)
    goal = await job_store.goals.set_goal(
        thread_id=job["thread_id"], user_id=job["user_id"], goal=GoalInput(objective="ship it")
    )
    assert goal is not None
    async with job_store.goal_wakeups.transaction() as conn:
        round_job = await job_store.conversation_commands.create_goal_round(
            conn=conn,
            thread_id=job["thread_id"],
            goal_id=goal["goal_id"],
            revision=goal["revision"],
            round_number=1,
            prompt='<goal_round kind="work" round="1">',
            client_request_id=f"goal:{job['thread_id']}:{goal['goal_id']}:work:1",
            client_request_fingerprint="goal-round:work:1",
        )
    assert round_job is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)

    for attempt in range(1, INVALID_REPORTS_OF_ONE_HOST + 1):
        claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
        assert claim is not None and claim["id"] == round_job["id"]
        assert await job_store.attempt_commands.release_claim(
            job_id=round_job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            reason="sandbox_checkpoint_invalid",
            retry_after_seconds=0,
        )
        if attempt < INVALID_REPORTS_OF_ONE_HOST:
            assert (await job_store.goals.get_goal(thread_id=job["thread_id"]))["state"] == "active"
            await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[attempt - 1])

    assert (await _state(job_pool))["state"] == "lost"
    failed = await job_store.conversation_queries.get_job(round_job["id"])
    assert failed is not None and failed["state"] == "failed"
    after = await job_store.goals.get_goal(thread_id=job["thread_id"])
    assert (after["state"], after["pause_reason"]) == ("paused", "execution_failed")
    assert "could not be restored" in after["pause_detail"]


async def test_restore_failures_during_a_short_outage_do_not_lose_the_chat(
    job_pool, job_store: Storage
):
    """Two minutes of a registry or S3 outage fail every restore tried in them."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)

    # A claim every ten seconds, as fast as the queue hands the turn out, and
    # every restore fails at once.
    for _ in range(12):
        claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
        if claim is not None:
            assert await job_store.attempt_commands.release_claim(
                job_id=follow_up["id"],
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                reason="sandbox_restore_failed",
                retry_after_seconds=0,
            )
        await _age_restore_failure(job_pool, 10)

    state = await _state(job_pool)
    assert state["state"] == "cold"
    assert state["restore_attempts"] == 2
    waiting = await job_store.conversation_queries.get_job(follow_up["id"])
    assert waiting is not None and waiting["state"] == "queued"

    # The outage is over before the next wait is.
    await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[1])
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    reserved = await _reserve(job_store, follow_up, claim, "runner-c")
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    restored = await _state(job_pool)
    assert restored["state"] == "running"
    assert restored["restore_attempts"] == 0


async def test_claims_handed_back_before_the_restore_began_spend_no_attempt(
    job_pool, job_store: Storage
):
    """A claim given back before its host reserved the group never reached the checkpoint.

    The hand-over gives a claim back when it cannot mint the turn's credentials
    or the host lacks something the turn needs, and a host gives one back when
    it cannot launch the turn. Each of them counted as a failed restore: it
    started the next wait, and the fourth lost the chat for good though nothing
    had read its checkpoint.
    """
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    # One restore did fail, and its wait has passed.
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None
    assert await job_store.attempt_commands.release_claim(
        job_id=follow_up["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="sandbox_restore_failed",
        retry_after_seconds=0,
    )
    await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[0])

    # The hand-over's reasons, then the host's.
    for reason in ("credential_unavailable", "claim_failed", "launch_failed", "storage_pressure"):
        claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
        assert claim is not None and claim["id"] == follow_up["id"]
        assert await job_store.attempt_commands.release_claim(
            job_id=follow_up["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            reason=reason,
            retry_after_seconds=30,
        )
        state = await _state(job_pool)
        assert (state["state"], state["restore_attempts"], state["restore_attempt_id"]) == (
            "cold",
            1,
            None,
        )
        waiting = await job_store.conversation_queries.get_job(follow_up["id"])
        assert waiting is not None and waiting["state"] == "queued"
        # Only the queue's own delay holds the turn back: no new wait starts.
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET claim_retry_at = NULL WHERE id = $1", follow_up["id"]
            )

    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    reserved = await _reserve(job_store, follow_up, claim, "runner-c")
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    assert (await _state(job_pool))["state"] == "running"


async def test_a_claim_handed_back_after_its_host_reserved_the_group_counts(
    job_pool, job_store: Storage
):
    """Once its host reserved the group, a restore may have begun, whatever ended it."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None
    await _reserve(job_store, follow_up, claim, "runner-c")

    # Grant renewal gives up on the attempt while the host restores.
    assert await job_store.attempt_commands.release_claim(
        job_id=follow_up["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        retry_after_seconds=0,
    )

    state = await _state(job_pool)
    assert (state["state"], state["restore_attempts"], state["restore_attempt_id"]) == (
        "cold",
        1,
        None,
    )
    member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert member is not None and member["active_attempt_id"] is None
    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None
    await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[0])
    retry = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert retry is not None and retry["id"] == follow_up["id"]


async def test_an_expired_restore_returns_the_group_and_requeues_the_turn(
    job_pool, job_store: Storage
):
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None
    await _reserve(job_store, follow_up, claim, "runner-c")
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            claim["attempt_id"],
        )
    # The group's activity before the restore lies long in the past.
    await _age_restore_failure(job_pool, 3600)

    await job_store.attempt_commands.reap_expired()

    state = await _state(job_pool)
    assert state["state"] == "cold"
    assert state["restore_attempt_id"] is None
    requeued = await job_store.conversation_queries.get_job(follow_up["id"])
    assert requeued is not None and requeued["state"] == "queued"
    member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert member is not None
    # Nothing ran: the chat's context is the checkpoint's, not lost.
    assert member["context_status"] != "lost"
    assert member["active_attempt_id"] is None
    # The lapsed lease counts as a failed restore: the next try waits from it.
    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None
    await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[0])
    retry = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert retry is not None and retry["thread_sandbox"]["generation"] == 3


async def test_a_restore_its_runner_left_unconfirmed_is_replaced_by_the_next_claim(
    job_pool, job_store: Storage
):
    """The manager granted a lease nobody confirmed; the same host claims the chat again."""
    manager = _RestoringManager()
    supervisor = hooked_supervisor(manager, restore_checkpoint=lambda _sandbox, _restore: "image")

    def acquire(claim: dict, reserved: dict) -> SharedSessionLease:
        """What the host's sandbox manager does with this claim's acquire."""
        return supervisor.acquire(
            ChatSandboxSpec.from_reservation(reserved, origin_thread_id=job["thread_id"]),
            thread_id=job["thread_id"],
            owner=f"attempt:{claim['attempt_id']}",
            activation_generation=reserved["activation_generation"],
            has_settled_context=True,
            manifest=[SharedMemberManifest(**m) for m in member_manifest([reserved])],
            restore=CheckpointRestore(**reserved["restore"]),
        )

    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None
    acquire(claim, await _reserve(job_store, follow_up, claim, "runner-c"))
    # The runner is gone before it confirms the container.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            claim["attempt_id"],
        )
    await job_store.attempt_commands.reap_expired()
    assert (await _state(job_pool))["state"] == "cold"
    await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[0])

    retry = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert retry is not None and retry["id"] == follow_up["id"]
    reserved = await _reserve(job_store, follow_up, retry, "runner-c")
    lease = acquire(retry, reserved)
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, retry, reserved),
        container_id=lease.container_id,
        context_status=lease.context_status,
    )

    state = await _state(job_pool)
    assert (state["state"], state["generation"], state["container_id"]) == (
        "running",
        3,
        lease.container_id,
    )
    assert [item.container_id for item in manager.list().readable] == [lease.container_id]


async def test_a_turn_finished_during_restore_keeps_the_context(job_pool, job_store: Storage):
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None
    await _reserve(job_store, follow_up, claim, "runner-c")

    assert await job_store.attempt_commands.transition(
        job_id=follow_up["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="failed",
        detail="restore failed",
    )

    assert (await _state(job_pool))["state"] == "cold"
    member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert member is not None and member["context_status"] != "lost"


@pytest.mark.parametrize(
    "spoil",
    ["no_sequence", "local_image", "unsettled_member", "started_after"],
)
async def test_a_group_its_checkpoint_does_not_cover_stays_on_its_host(
    job_pool, job_store: Storage, spoil: str
):
    job, group = await _settled_stopped_group(job_pool, job_store)
    changes: dict[str, Any] = {}
    if spoil == "no_sequence":
        changes["start_seq"] = None
    elif spoil == "local_image":
        changes["base_image"] = "cloud-agent-sandbox@sha256:" + "a" * 64
    elif spoil == "unsettled_member":
        changes["members"] = [{"thread_id": job["thread_id"], "last_settled_job_id": None}]
    await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job, **changes)
    )
    if spoil == "started_after":
        # Opening the workspace starts the container after the checkpoint.
        fenced = await _count_start(job_store, job)
        assert fenced is not None and fenced[0] == "stopped"

    # Nowhere to move it, so the administrator removes the host anyway.
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"

    state = await _state(job_pool)
    assert state["state"] == "stopped"
    assert state["host"] == "runner-a"


async def test_a_checkpoint_after_a_workspace_request_still_covers_the_group(
    job_pool, job_store: Storage
):
    """The fence a workspace request took is the one its run's checkpoint names.

    The web app reads a chat's Git status after every turn. That request
    fences the group after its job was read, so a manager told the job's own
    sequence labelled the run one behind: no checkpoint of its stop ever
    covered the group, and on staging two expiring hosts lost every chat.
    """
    job, group = await _settled_stopped_group(job_pool, job_store)

    fenced = await _count_start(job_store, job)
    assert fenced == ("stopped", group["start_seq"] + 1)

    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a",
        thread_id=job["thread_id"],
        checkpoint=_receipt(group, job, start_seq=fenced[1]),
    )
    assert (await _state(job_pool))["restore_checkpoint_id"] == "c" * 32


async def test_a_request_made_for_an_earlier_generation_counts_no_start(
    job_pool, job_store: Storage
):
    """A host can take a chat back: it holds the chat again, in another container."""
    job, group = await _covered(job_pool, job_store)
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET generation = 2")

    assert await _count_start(job_store, job) == ("moved", None)

    assert (await _state(job_pool))["restore_checkpoint_id"] == "c" * 32
    counted = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert counted is not None and counted["start_seq"] == group["start_seq"]


class _HostManager(AnswersCalls):
    """The sandbox manager of the group's host, which may not answer."""

    def __init__(
        self, *, answers: bool = True, meanwhile: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        self._answers = answers
        #: What happens elsewhere while the manager answers a registration.
        self._meanwhile = meanwhile
        #: The start fence the last request named; the host labels its run with it.
        self.start_seq: int | None = None

    @answers(REGISTER_GROUP)
    async def registers(self, _asked: Asked) -> dict[str, Any]:
        if self._meanwhile is not None:
            await self._meanwhile()
        if not self._answers:
            raise SandboxManagerError(503, "The shared chat supervisor is temporarily unavailable.")
        return REGISTERED

    def with_start_fence(self, count_start: Callable[[], Awaitable[int | None]]) -> Any:
        self._count_start = count_start
        return self

    async def request(self) -> None:
        """A workspace request, which takes its fence as the real client's does."""
        self.start_seq = await self._count_start()


async def _open(store: Storage, job: Any) -> ChatWorkspace:
    return await ChatWorkspace.at_host(job, every_repository(job), store)


async def test_a_chat_opened_while_its_host_is_down_still_moves_to_another(
    job_pool, job_store: Storage, monkeypatch
):
    """The page reads Git status as it opens; that request starts nothing on a dead host.

    Counted as a start, it dropped the restore point, and the next message waited for a host that
    never came back.
    """
    job, _ = await _covered(job_pool, job_store)
    monkeypatch.setattr(
        sandbox_manager_routing, "_client_for", lambda _host: _HostManager(answers=False)
    )
    opened = await job_store.conversation_queries.get_job(job["id"])
    assert opened is not None

    with pytest.raises(Unavailable) as refused:
        await _open(job_store, opened)
    assert as_http_exception(refused.value).status_code == 503

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - interval '2 hours' "
            "WHERE host = 'runner-a'"
        )
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await _host(job_store, "runner-b", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-b", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    assert claim["thread_sandbox"]["restore"]["checkpoint_id"] == "c" * 32


@pytest.mark.parametrize(
    ("running", "refusal"), [(False, "workspace_restoring"), (True, "workspace_not_ready")]
)
@pytest.mark.parametrize("taken_during", ["registration", "preparation"])
async def test_a_request_to_the_host_a_chat_just_left_starts_nothing_there(
    job_pool, job_store: Storage, monkeypatch, taken_during: str, running: bool, refusal: str
):
    """Another host may take the chat while the old one still answers a registration.

    Counted, the start would belong to the new host's group and drop its restore point, and the
    request would start the container left on the old host: two hosts would run one sandbox.
    """
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    await _host(job_store, "runner-b", _RESTORE_HOST)

    async def taken() -> None:
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - interval '2 hours' "
                "WHERE host = 'runner-a'"
            )
        claim = await _claim(job_store, "runner-b", _RESTORE_HOST)
        assert claim is not None and claim["id"] == follow_up["id"]
        reserved = await _reserve(job_store, follow_up, claim, "runner-b")
        if running:
            assert await job_store.sandbox.mark_thread_sandbox_running(
                **_fence(follow_up, claim, reserved),
                container_id="container-b",
                context_status="restored",
            )

    manager = _HostManager(meanwhile=taken if taken_during == "registration" else None)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
    opened = await job_store.conversation_queries.get_job(job["id"])
    assert opened is not None
    counted: list[int] = []

    async def count() -> None:
        group = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
        assert group is not None and group["host"] == "runner-b"
        counted.append(group["start_seq"])

    with pytest.raises(Refused) as refused:
        assert (await _open(job_store, opened)).host is manager
        if taken_during == "preparation":
            # Opening a terminal reads its environment between the two steps, and the request may
            # wait for the chat's earlier ones.
            await taken()
            await count()
        await manager.request()
    await count()

    assert as_http_exception(refused.value).status_code == 409
    assert refused.value.type == refusal
    assert manager.start_seq is None, "the old host was sent a start"
    # Only the claiming turn counted starts; the refused request added none.
    assert len(set(counted)) == 1
    assert counted[0] == opened["thread_sandbox"]["start_seq"] + 1


async def test_a_run_whose_terminals_were_listed_is_covered_by_its_checkpoint(
    job_pool, job_store: Storage, monkeypatch
):
    """A listing never tells the host a fence, so the run keeps the one its Git read named."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    manager = _HostManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
    opened = await job_store.conversation_queries.get_job(job["id"])
    assert opened is not None

    assert (await _open(job_store, opened)).host is manager
    await manager.request()
    assert await registered_host(job_store, opened) is manager
    assert manager.start_seq == group["start_seq"] + 1

    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a",
        thread_id=job["thread_id"],
        checkpoint=_receipt(group, job, start_seq=manager.start_seq),
    )
    assert (await _state(job_pool))["restore_checkpoint_id"] == "c" * 32


async def test_a_repeated_receipt_cannot_cover_the_group_again(job_pool, job_store: Storage):
    job, group = await _covered(job_pool, job_store)
    fenced = await _count_start(job_store, job)
    assert fenced is not None and fenced[0] == "stopped"

    # The next beat repeats the same receipt; it must not restore the point.
    assert not await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )

    assert (await _state(job_pool))["restore_checkpoint_id"] is None


async def test_a_running_observation_drops_the_restore_point(job_pool, job_store: Storage):
    job, group = await _covered(job_pool, job_store)

    await job_store.sandbox.reconcile_thread_sandbox_observation(
        thread_id=job["thread_id"],
        host="runner-a",
        sandbox_id=group["sandbox_id"],
        container_id="container-aa",
        sandbox_generation=1,
        running=True,
    )

    assert (await _state(job_pool))["restore_checkpoint_id"] is None


async def test_workspace_requests_wait_for_a_cold_group(job_pool, job_store: Storage):
    job, _ = await _covered(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"

    assert await _count_start(job_store, job) == ("cold", 2)
    # The fence never discards the checkpoint a cold group is restored from.
    assert (await _state(job_pool))["restore_checkpoint_id"] == "c" * 32


async def test_a_workspace_request_hands_on_a_group_its_late_checkpoint_covers(
    job_pool, job_store: Storage
):
    """A request before the reaper's next pass moves the group instead of starting it.

    Started on the removed machine, which never reports its stop, the group
    would lose the checkpoint's cover for good.
    """
    job, group = await _settled_stopped_group(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )

    assert await _count_start(job_store, job) == (
        "cold",
        None,
    )

    state = await _state(job_pool)
    assert (state["state"], state["restore_checkpoint_id"]) == ("cold", "c" * 32)


async def test_a_workspace_request_to_a_removed_hosts_group_starts_nothing(
    job_pool, job_store: Storage
):
    """Refused without a fence, so a checkpoint still in flight moves the group.

    A beat authenticated before the revocation may finish writing after it.
    Its checkpoint then covers a stopped group bound to a host that will never
    beat again, and the revocation's hand-over has already looked.
    """
    job, group = await _settled_stopped_group(job_pool, job_store)
    # Its checkpoint is not here yet, so the administrator agrees to leave it.
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"

    assert await _count_start(job_store, job) == (
        "host_revoked",
        None,
    )

    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )
    assert (await _state(job_pool))["state"] == "stopped"
    assert await job_store.host_pool.finish_host_removals() == []
    assert (await _state(job_pool))["state"] == "cold"


async def test_a_refused_fork_still_hands_a_removed_hosts_covered_group_on(
    job_pool, job_store: Storage
):
    """The revocation check moves a covered group even though the Fork is refused."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )

    assert await refused_fork(job_store, job, "fork-of-a-covered-group") == "sandbox_not_ready"
    state = await _state(job_pool)
    assert (state["state"], state["restore_checkpoint_id"]) == ("cold", "c" * 32)


async def test_a_fork_that_waited_on_the_revocation_starts_nothing(job_pool, job_store: Storage):
    """A Fork that read its host before the revocation committed checks it again.

    It waits on the group the revocation holds, and finds the host gone once
    it has the group.
    """
    job, group = await _settled_stopped_group(job_pool, job_store)
    async with job_pool.acquire() as revoking, revoking.transaction():
        await revoking.execute(
            "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE", group["sandbox_id"]
        )
        fork = asyncio.create_task(
            job_store.session_fork.prepare_session_fork(
                source_job_id=job["id"],
                user_id=job["user_id"],
                idempotency_key="fork-across-removal",
            )
        )
        await _waiting_on(job_pool, await revoking.fetchval("SELECT pg_backend_pid()"))
        await revoking.execute(
            "UPDATE agent_runner_hosts SET status = 'disabled', credential_hash = NULL "
            "WHERE host = 'runner-a'"
        )

    with pytest.raises(ForkRefused) as refused:
        await asyncio.wait_for(fork, 10)
    assert refused.value.code == "host_removed"
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=_receipt(group, job)
    )
    assert await job_store.host_pool.finish_host_removals() == []
    assert (await _state(job_pool))["state"] == "cold"


async def test_forgetting_a_removed_host_leaves_its_cold_groups_restorable(
    job_pool, job_store: Storage
):
    job, _ = await _covered(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "cold"

    # The group no longer needs this machine: any restore-capable host takes it.
    assert await job_store.host_pool.forget_runner_host(host="runner-a") == "deleted"

    assert await job_store.host_pool.get_host(host="runner-a") is None
    # It keeps naming the host it last ran on until a claim moves it.
    forgotten = await _state(job_pool)
    assert forgotten["state"] == "cold"
    assert forgotten["host"] == "runner-a"
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    reserved = await _reserve(job_store, follow_up, claim, "runner-c")
    assert reserved["restore"]["checkpoint_id"] == "c" * 32
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    restored = await _state(job_pool)
    assert (restored["state"], restored["host"], restored["generation"]) == (
        "running",
        "runner-c",
        2,
    )


async def test_a_removed_hosts_uncovered_group_still_keeps_it_from_being_forgotten(
    job_pool, job_store: Storage
):
    """A stopped group with no covering checkpoint continues only on that host."""
    await _settled_stopped_group(job_pool, job_store)
    # It cannot move, so the administrator is asked before it is left there.
    assert await job_store.host_pool.remove_host(host="runner-a") == "cannot_move"
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "stopped"

    assert (
        await job_store.host_pool.forget_runner_host(host="runner-a") == "retained_groups_present"
    )
    assert await job_store.host_pool.get_host(host="runner-a") is not None


async def test_expired_attempt_cannot_settle_or_finish_after_its_final_frame(
    job_pool, job_store: Storage
):
    """A delayed hint 409 cannot allow the worker to commit a stale outcome."""
    await _enable_archives(job_store)
    await _host(job_store, "runner-a", _ARCHIVE_HOST)
    job = await _create_job(job_store)
    claim = await _claim(job_store, "runner-a", _ARCHIVE_HOST)
    assert claim is not None
    sandbox = await _reserve(job_store, job, claim, "runner-a")
    residency = await job_store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert residency is not None
    fence = _fence(job, claim, sandbox)
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-aa", context_status="new"
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=residency["generation"], job_id=job["id"]
    )
    # The stream has returned; the background hint's 409 has not yet arrived.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' WHERE id = $1",
            claim["attempt_id"],
        )
    assert (
        await job_store.sandbox.settle_thread_sandbox(
            **fence,
            residency_generation=residency["generation"],
            job_id=job["id"],
            context_status="live",
            native_session_id="native-stale",
            idle_timeout_seconds=15,
            base_sha=job["base_sha"],
        )
        is None
    )
    assert not await job_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="succeeded",
    )
    current = await job_store.conversation_queries.get_job(job["id"])
    assert current["state"] == "running"
    assert current["native_turn_no"] is None

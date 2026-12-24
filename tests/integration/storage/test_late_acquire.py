"""A message after one whose sandbox was prepared too late runs, instead of finding the chat busy."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.archive_policy import hooked_supervisor
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    ARCHIVE_HOST,
    claim_on_host,
    enable_archives,
    enrol_host,
    sandbox_fence,
)
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
from cloud_agent_shared.sandbox_manager_wire import member_manifest

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Turn:
    """One claimed turn, its reservation, and the lease its acquire took."""

    def __init__(self, job: dict, claim: dict, reserved: dict, lease: Any) -> None:
        self.job, self.claim, self.reserved, self.lease = job, claim, reserved, lease
        self.fence = sandbox_fence(job, claim, reserved)


async def _acquired(store: Storage, supervisor: Any, job: dict) -> _Turn:
    claim = await claim_on_host(store, "runner-a", ARCHIVE_HOST)
    assert claim is not None and claim["id"] == job["id"]
    reserved = await store.sandbox.reserve_thread_sandbox(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id="asbx_late",
        container_name="cloud-agent-chat-late",
        runtime_id="claude-code",
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=claim.get("sandbox_image_digest"),
        execution_profile=job["execution_profile"],
    )
    assert reserved is not None
    lease = supervisor.acquire(
        ChatSandboxSpec.from_reservation(reserved, origin_thread_id=job["thread_id"]),
        thread_id=job["thread_id"],
        owner=f"attempt:{claim['attempt_id']}",
        activation_generation=reserved["activation_generation"],
        has_settled_context=bool(reserved["last_settled_job_id"]),
        manifest=[SharedMemberManifest(**m) for m in member_manifest([reserved])],
        expected_container_id=reserved["container_id"],
        wait_until=0.0,
    )
    return _Turn(job, claim, reserved, lease)


async def _run(store: Storage, supervisor: Any, turn: _Turn) -> None:
    """Run the turn to its end in the sandbox and in the database."""
    thread_id, token, job = turn.job["thread_id"], turn.lease.token, turn.job
    residency = await store.residency.establish_residency(
        thread_id=thread_id,
        attempt_id=turn.claim["attempt_id"],
        lease_generation=turn.claim["lease_generation"],
        host="runner-a",
        sandbox_id="asbx_late",
        ttl_seconds=1800,
    )
    assert residency is not None
    assert await store.sandbox.mark_thread_sandbox_running(
        **turn.fence,
        container_id=turn.lease.container_id,
        context_status=turn.lease.context_status,
    )
    native = turn.reserved["native_session_id"]
    supervisor.ensure_resident(
        thread_id,
        token,
        replace(
            _launch(thread_id, native_session_id=native, slot=0),
            residency_generation=residency["generation"],
        ),
    )
    assert await store.sandbox.admit_thread_sandbox_turn(
        **turn.fence, residency_generation=residency["generation"], job_id=job["id"]
    )
    running = supervisor.start_turn(
        thread_id, token, prompt=job["task_prompt"], model="m", reasoning_effort=None
    )
    supervisor.complete_turn(thread_id, token, running)
    settled = supervisor.settle(thread_id, token, job_id=job["id"], context_status="live")
    assert await store.sandbox.settle_thread_sandbox(
        **turn.fence,
        residency_generation=residency["generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id=settled.native_session_id,
        idle_timeout_seconds=1200,
        base_sha=job["base_sha"],
    )
    await _end(store, turn, "succeeded")


async def _end(store: Storage, turn: _Turn, state: str) -> None:
    assert await store.attempt_commands.transition(
        job_id=turn.job["id"],
        attempt_id=turn.claim["attempt_id"],
        lease_generation=turn.claim["lease_generation"],
        from_states=("running",),
        to_state=state,
    )


async def _follow_up(pool: Any, job: dict, prompt: str) -> dict:
    message = await append_follow_up(pool, parent_job_id=job["id"], user_id="user-1", prompt=prompt)
    assert message is not None and message.get("error") is None
    return message


async def test_the_next_message_runs_after_an_acquire_answered_too_late(
    job_pool, job_store: Storage
):
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", ARCHIVE_HOST)
    supervisor = hooked_supervisor(
        StandInManager(), idle_timeout_s=1200, transport_factory=StandInTransportFactory()
    )
    first = await _acquired(job_store, supervisor, await create_job(job_store))
    await _run(job_store, supervisor, first)

    # The runner gives up on this one before the sandbox manager answers, and ends its turn.
    late = await _acquired(job_store, supervisor, await _follow_up(job_pool, first.job, "go on"))
    assert await job_store.sandbox.abandon_thread_sandbox(
        **late.fence, lost=False, detail="not prepared", idle_timeout_seconds=1200
    )
    await _end(job_store, late, "failed")

    again = await _acquired(
        job_store, supervisor, await _follow_up(job_pool, late.job, "try again")
    )
    assert again.lease.context_status == "live"
    with pytest.raises(SessionLeaseLost):
        supervisor.abandon(late.job["thread_id"], late.lease.token, lost=True)
    await _run(job_store, supervisor, again)

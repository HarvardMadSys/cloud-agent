"""A shared chat's retained turn and its Fork, as its runner and coordinator leave them.

For tests that need a Fork ready to finalize against a real database: a chat
reserved on a shared group, one turn run and settled in it, then a Fork of it
prepared, its coordinator claimed, both residencies established and the host's
receipt recorded.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import reserve_shared_chat

from cloud_agent.ports.session_fork import ForkRefusalCode, ForkRefused
from cloud_agent.storage.repositories import session_fork as session_fork_module

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


async def run_turn(
    store: Storage,
    job: dict,
    claim: dict,
    sandbox: dict,
    *,
    context_status: str = "new",
    container_id: str = "container-lock-order",
) -> None:
    """Start, admit, settle and finish one retained turn, as its runner does."""
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await store.sandbox.mark_thread_sandbox_running(
        **fence, container_id=container_id, context_status=context_status
    )
    assert await store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )
    assert await store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-lock-order",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert await store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )


async def refused_fork(store: Storage, job: dict, idempotency_key: str) -> ForkRefusalCode:
    """Why the store refuses to start a Fork of ``job``; fails if it starts one."""
    with pytest.raises(ForkRefused) as refused:
        await store.session_fork.prepare_session_fork(
            source_job_id=job["id"], user_id=job["user_id"], idempotency_key=idempotency_key
        )
    return refused.value.code


async def forked(store: Storage, monkeypatch, *, target_sorts_first: bool) -> tuple[dict, dict]:
    """A Fork of a settled chat, its coordinator claimed and both residencies established.

    A new chat's id is random, so a Fork's target sorts before its source half
    the time; this one's sorts first, or last, as asked.
    """
    job, claim, sandbox = await reserve_shared_chat(store)
    await run_turn(store, job, claim, sandbox)
    target = "athr_" + ("0" if target_sorts_first else "f") * 16
    monkeypatch.setattr(session_fork_module, "new_thread_id", lambda: target)
    operation = await store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=job["user_id"], idempotency_key="lock-order-fork"
    )
    assert operation is not None
    assert (operation["target_thread_id"] < job["thread_id"]) is target_sorts_first
    assert await store.session_fork.claim_session_fork_materialization(
        operation_id=operation["id"], coordinator_token="coordinator", lease_seconds=990
    )
    residencies = await store.session_fork.establish_session_fork_residencies(
        operation_id=operation["id"], coordinator_token="coordinator", ttl_seconds=120
    )
    assert residencies is not None
    return {**operation, "residencies": residencies}, job


async def materialized(store: Storage, operation: dict) -> None:
    """Record the host's receipt for the Fork, as its coordinator does."""
    residencies = operation["residencies"]
    receipt = {
        key: operation[key]
        for key in (
            "sandbox_id",
            "sandbox_generation",
            "container_id",
            "runtime_id",
            "runtime_version",
            "source_thread_id",
            "source_native_session_id",
            "target_thread_id",
            "target_resident_slot_id",
        )
    }
    recorded = await store.session_fork.record_session_fork_materialized(
        operation_id=operation["id"],
        coordinator_token="coordinator",
        receipt={
            **receipt,
            "operation_id": operation["id"],
            "target_native_session_id": "native-child",
            "source_residency_generation": residencies["source"]["generation"],
            "target_residency_generation": residencies["target"]["generation"],
            "source_process_generation": 2,
            "target_process_generation": 1,
        },
    )
    assert recorded is not None and recorded["state"] == "materialized"

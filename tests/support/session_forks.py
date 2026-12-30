"""A shared chat's retained turn and its Fork, as its runner and coordinator leave them.

For tests that need a Fork ready to finalize against a real database: a chat
reserved on a shared group, one turn run and settled in it, then a Fork of it
prepared, its coordinator claimed, both residencies established and the host's
receipt recorded.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support import agent_jobs
from tests.support.agent_jobs import claim_job, reserve_shared_chat, shared_claim_attestation
from tests.support.follow_ups import append_follow_up

from cloud_agent.domain.session_fork import ForkRefusalCode, ForkRefused
from cloud_agent.storage.repositories import session_fork as session_fork_module
from cloud_agent_shared.shared_protocol import WORKSPACE_COPY_CAPABILITY, chat_container_name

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
        to_state="succeeded",
    )


async def claim_shared(store: Storage) -> dict:
    """The claim that the chat's host makes for the next queued turn."""
    claim = await claim_job(
        store,
        worker_id="next-worker",
        lease_ttl_seconds=60,
        host="shared-runner",
        host_credential_hash="test-credential-hash",
        claim_attestation=shared_claim_attestation(),
    )
    assert claim is not None
    return claim


async def follow_up_turn(
    pool: Any, store: Storage, previous: dict, sandbox: dict
) -> tuple[dict, dict, dict]:
    """The chat's next turn, claimed and reserved on the sandbox it has."""
    job = await append_follow_up(
        pool, parent_job_id=previous["id"], user_id=previous["user_id"], prompt="and then"
    )
    return job, *await reserve_follow_up(store, job, sandbox)


async def reserve_follow_up(store: Storage, job: dict, sandbox: dict) -> tuple[dict, dict]:
    """Claim the queued turn ``job`` and reserve the sandbox its chat has."""
    claim = await claim_shared(store)
    assert claim["id"] == job["id"]
    kept = (
        "sandbox_id",
        "container_name",
        "runtime_id",
        "runtime_version",
        "sandbox_image_digest",
        "execution_profile",
    )
    reserved = await store.sandbox.reserve_thread_sandbox(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        **{column: sandbox[column] for column in kept},
    )
    assert reserved is not None
    return claim, reserved


async def refused_fork(store: Storage, job: dict, idempotency_key: str) -> ForkRefusalCode:
    """Why the store refuses to start a Fork of ``job``; fails if it starts one."""
    with pytest.raises(ForkRefused) as refused:
        await store.session_fork.prepare_session_fork(
            source_job_id=job["id"], user_id=job["user_id"], idempotency_key=idempotency_key
        )
    return refused.value.code


async def forked(
    store: Storage,
    monkeypatch,
    *,
    target_sorts_first: bool,
) -> tuple[dict, dict]:
    """A Fork of a settled chat, its coordinator claimed and both residencies established.

    A new chat's id is random, so a Fork's target sorts before its source half
    the time; this one's sorts first, or last, as asked.
    """
    job, claim, sandbox = await reserve_shared_chat(store)
    await run_turn(store, job, claim, sandbox)
    return await fork_of(
        store,
        monkeypatch,
        job,
        target="athr_" + ("0" if target_sorts_first else "f") * 16,
        idempotency_key="lock-order-fork",
    ), job


def hosts_can_copy_workspaces(monkeypatch) -> None:
    """Have the hosts of the test, enrolled after this, make Forks with their own files."""
    capable = [*agent_jobs.SHARED_HOST_CAPABILITIES, WORKSPACE_COPY_CAPABILITY]
    monkeypatch.setattr(agent_jobs, "SHARED_HOST_CAPABILITIES", capable)


async def fork_of(
    store: Storage,
    monkeypatch,
    job: dict,
    *,
    target: str,
    idempotency_key: str,
    own_workspace: bool = False,
) -> dict:
    """A Fork of the settled turn ``job`` as chat ``target``, both residencies established."""
    monkeypatch.setattr(session_fork_module, "new_thread_id", lambda: target)
    operation = await store.session_fork.prepare_session_fork(
        source_job_id=job["id"],
        user_id=job["user_id"],
        idempotency_key=idempotency_key,
        own_workspace=own_workspace,
    )
    assert operation is not None
    assert operation["target_thread_id"] == target
    assert await store.session_fork.claim_session_fork_materialization(
        operation_id=operation["id"], coordinator_token="coordinator", lease_seconds=990
    )
    residencies = await store.session_fork.establish_session_fork_residencies(
        operation_id=operation["id"], coordinator_token="coordinator", ttl_seconds=120
    )
    assert residencies is not None
    return {**operation, "residencies": residencies}


def _copied(operation: dict, files: str) -> dict[str, str]:
    sandbox_id = operation["own_sandbox_id"]
    return {
        "sandbox_id": sandbox_id,
        "container_id": f"container-of-{sandbox_id}",
        "container_name": chat_container_name(operation["target_thread_id"], sandbox_id),
        "files": files,
    }


async def materialized(store: Storage, operation: dict, *, files: str | None = None) -> None:
    """Record the host's receipt for the Fork, as its coordinator does."""
    recorded = await record_receipt(store, operation, files=files)
    assert recorded is not None and recorded["state"] == "materialized"


async def record_receipt(
    store: Storage, operation: dict, *, files: str | None = None
) -> dict | None:
    """The store's answer to the host's receipt for the Fork.

    ``files`` says which files a child with a sandbox of its own got: ``point`` or ``now``.
    """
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
    return await store.session_fork.record_session_fork_materialized(
        operation_id=operation["id"],
        coordinator_token="coordinator",
        receipt={
            **receipt,
            "operation_id": operation["id"],
            "target_native_session_id": f"native-{operation['target_thread_id']}",
            "source_residency_generation": residencies["source"]["generation"],
            "target_residency_generation": residencies["target"]["generation"],
            "source_process_generation": 2,
            "target_process_generation": 1,
            **({} if files is None else {"copy": _copied(operation, files)}),
        },
    )

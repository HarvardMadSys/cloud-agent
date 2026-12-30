"""Jobs queued, claimed, reserved and settled through the real store, for storage tests.

:func:`create_job` queues a job with sensible defaults, and :func:`claim_job`
claims one through the enrolled shared-session contract production uses: the
fence :func:`shared_claim_attestation` returns, from a host advertising
:data:`SHARED_HOST_CAPABILITIES`. :func:`reserve_shared_chat` and
:func:`reserve_retained_chat` go on to reserve a shared-live chat or a
single-member retained group under a real database fence. :func:`settled`
stands in for the runner's settlement, and :func:`expire_attempt` moves an
attempt's lease into the past. :func:`job_events` reads what a job has stored.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage


SHARED_HOST_CAPABILITIES = [
    SHARED_SANDBOX_CAPABILITY,
    shared_deployment_capability("test-deployment"),
]


async def create_job(store: Storage, **overrides) -> dict:
    """Create a job with sensible defaults."""
    params = {
        "user_id": "user-1",
        "repo": "example-org/example-repo",
        "task_prompt": "fix the flaky test",
        "runtime": "claude-code",
        "model": "glm-5.1",
        "base_sha": "deadbeef",
        "environment_selection": {},
    }
    params.update(overrides)
    if params["environment_selection"] is None:
        params["environment_selection"] = {}
    return await store.conversation_commands.create_job(**params)


async def job_events(pool: asyncpg.Pool, job_id: str) -> list[dict]:
    """The events stored for the job, oldest first, each with its ``payload`` parsed."""
    rows = await pool.fetch(
        "SELECT id, attempt_id, seq, event_type, payload FROM agent_job_events "
        "WHERE job_id = $1 ORDER BY id",
        job_id,
    )
    return [{**row, "payload": row["payload"] and json.loads(row["payload"])} for row in rows]


async def settled(pool, store: Storage, job_id: str) -> None:
    """Stand in for the runner's settlement: a success carries its native ordinal.

    The runner settles the shared workspace before it reports success and the
    settlement assigns ``native_turn_no``; the schema refuses a succeeded row
    without one. Tests that skip the sandbox protocol and finish a job
    directly prepare that fact here, instead of the store guessing it.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET native_turn_no = turn_no "
            "WHERE id = $1 AND native_turn_no IS NULL",
            job_id,
        )


async def expire_attempt(pool, store: Storage, attempt_id: int) -> None:
    """Force an attempt's lease into the past."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            attempt_id,
        )


async def give_back(store: Storage, claim: dict) -> bool:
    """Hand a claim back whose turn a host may claim again at once, unlike in production."""
    return await store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        retry_after_seconds=0,
    )


async def as_released_by(pool, attempt_id: int, release: str) -> None:
    """Leave of a released attempt's reason only what a control plane of that release wrote.

    An ``earlier`` one wrote it to the event alone. For ``this`` one, the event is given another
    reason, so that a reader of the event is found out.
    """
    if release == "earlier":
        changed = await pool.fetchval(
            "UPDATE agent_attempts SET release_reason = NULL WHERE id = $1 RETURNING TRUE",
            attempt_id,
        )
    else:
        changed = await pool.fetchval(
            """UPDATE agent_job_events SET payload = '{"reason": "read_from_the_event"}'
            WHERE attempt_id = $1 AND event_type = 'attempt_aborted' RETURNING TRUE""",
            attempt_id,
        )
    assert changed


def shared_claim_attestation() -> dict[str, object]:
    """Return the exact process-local fence required for shared work."""
    return {
        "sandbox_image_digest": "sha256:shared-image",
        "runner_capabilities": SHARED_HOST_CAPABILITIES,
        "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
        "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
    }


_DEFAULT_CLAIM_VALUE = object()


async def claim_job(
    store: Storage,
    *,
    worker_id: str,
    lease_ttl_seconds: float,
    host: str = "runner-a",
    host_credential_hash: str | object = _DEFAULT_CLAIM_VALUE,
    claim_attestation: dict[str, object] | object = _DEFAULT_CLAIM_VALUE,
    expected_deployment_sha: str | None = None,
    max_running_turns_per_user: int = 0,
    running_turn_exceptions: bool = False,
    writes_records: bool = False,
) -> dict | None:
    """Claim through the enrolled shared-session contract used in production."""
    credential = (
        f"{host}-credential-hash"
        if host_credential_hash is _DEFAULT_CLAIM_VALUE
        else host_credential_hash
    )
    attestation = (
        shared_claim_attestation()
        if claim_attestation is _DEFAULT_CLAIM_VALUE
        else claim_attestation
    )
    assert isinstance(credential, str)
    assert isinstance(attestation, dict)
    if await store.host_pool.get_host(host=host) is None:
        await store.host_pool.register_host(
            host=host,
            credential_hash=credential,
            capabilities=SHARED_HOST_CAPABILITIES,
            slots_total=128,
        )
        await store.host_pool.record_host_heartbeat(
            host=host,
            capabilities=SHARED_HOST_CAPABILITIES,
            sandbox_image_digest="sha256:shared-image",
        )
    return await store.attempt_commands.claim_job(
        worker_id=worker_id,
        lease_ttl_seconds=lease_ttl_seconds,
        host=host,
        host_credential_hash=credential,
        claim_attestation=attestation,
        expected_deployment_sha=expected_deployment_sha,
        max_running_turns_per_user=max_running_turns_per_user,
        running_turn_exceptions=running_turn_exceptions,
        writes_records=writes_records,
    )


async def reserve_retained_chat(
    store: Storage,
) -> tuple[dict, dict, dict]:
    """Create a single-member shared group under a real database fence."""
    credential_hash = "runner-a-credential-hash"
    await store.host_pool.register_host(
        host="runner-a",
        credential_hash=credential_hash,
        capabilities=SHARED_HOST_CAPABILITIES,
        slots_total=4,
    )
    online = await store.host_pool.record_host_heartbeat(
        host="runner-a",
        capabilities=SHARED_HOST_CAPABILITIES,
        sandbox_image_digest="sha256:shared-image",
    )
    assert online is not None and online["status"] == "online"
    job = await create_job(store)
    claim = await claim_job(
        store,
        worker_id="w1",
        lease_ttl_seconds=60,
        host="runner-a",
        host_credential_hash=credential_hash,
        claim_attestation=shared_claim_attestation(),
    )
    assert claim is not None
    sandbox = await store.sandbox.reserve_thread_sandbox(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id="asbx_test",
        container_name="freeinference-chat-test",
        runtime_id="claude-code",
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=claim.get("sandbox_image_digest"),
        execution_profile=job["execution_profile"],
    )
    assert sandbox is not None
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert residency is not None
    sandbox = {**sandbox, "residency_generation": residency["generation"]}
    return job, claim, sandbox


async def reserve_shared_chat(
    store: Storage,
    *,
    user_id: str = "user-1",
    metadata: dict | None = None,
    plugins: list[dict] | None = None,
    task_prompt: str = "fix the flaky test",
    fork_helper_version: str | None = None,
    disk_limit_mib: int = 0,
    environment_selection: dict | None = None,
    repo: str | None = "example-org/example-repo",
    project_id: str | None = None,
    thread_repositories: list[dict] | None = None,
    base_sha: str | None = "a" * 40,
) -> tuple[dict, dict, dict]:
    """Create, claim, and reserve one capability-gated shared-live chat."""
    await store.host_pool.register_host(
        host="shared-runner",
        credential_hash="test-credential-hash",
        capabilities=SHARED_HOST_CAPABILITIES,
        slots_total=4,
    )
    online = await store.host_pool.record_host_heartbeat(
        host="shared-runner",
        capabilities=SHARED_HOST_CAPABILITIES,
        sandbox_image_digest="sha256:shared-image",
    )
    assert online is not None and online["status"] == "online"
    job = await create_job(
        store,
        user_id=user_id,
        repo=repo,
        project_id=project_id,
        thread_repositories=thread_repositories,
        base_sha=base_sha,
        metadata=metadata,
        plugins=plugins,
        task_prompt=task_prompt,
        environment_selection=environment_selection,
    )
    claim = await claim_job(
        store,
        worker_id="shared-worker",
        lease_ttl_seconds=60,
        host="shared-runner",
        host_credential_hash="test-credential-hash",
        claim_attestation=shared_claim_attestation(),
    )
    assert claim is not None and claim["id"] == job["id"]
    sandbox = await store.sandbox.reserve_thread_sandbox(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        sandbox_id="asbx_shared_test",
        container_name="freeinference-shared-test",
        runtime_id="claude-code",
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=claim.get("sandbox_image_digest"),
        execution_profile=job["execution_profile"],
        fork_helper_version=fork_helper_version,
        disk_limit_mib=disk_limit_mib,
    )
    assert sandbox is not None
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert residency is not None
    sandbox = {**sandbox, "residency_generation": residency["generation"]}
    return job, claim, sandbox

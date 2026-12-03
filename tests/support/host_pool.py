"""Hosts, claims and residencies set up directly, for the host pool's storage tests.

A host enrolled the way a real boot does, a job claimed by an enrolled and
exactly attested host, a running claim with the retained membership a
residency lives on, and the archive settings, drain epochs and heartbeat ages
those tests arrange and read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.host_pool import HOST_ENROLLING, hash_secret
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository


async def create_job(store: Storage, **overrides) -> dict:
    params = {
        "user_id": "u1",
        "repo": "acme/widgets",
        "task_prompt": "do the thing",
        "runtime": "claude-code",
        "model": "glm-5.1",
        "environment_selection": {},
    }
    params.update(overrides)
    return await store.conversation_commands.create_job(**params)


def archive_settings(**changes) -> dict:
    values = {
        "enabled": True,
        "region": "us-east-1",
        "kms_key_arn": (
            "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
        ),
        "expected_bucket_owner": "123456789012",
        "max_archive_bytes": 2 * 1024**3,
        "multipart_threshold_bytes": 8 * 1024**2,
        "multipart_part_bytes": 8 * 1024**2,
    }
    values.update(changes)
    return values


async def enrol(store: Storage, host: str, hosts: PostgresHostPoolRepository, **overrides) -> dict:
    """Register a host and put it online, the way a real boot does."""
    row = await hosts.register_host(
        host=host, credential_hash=hash_secret(f"cred-{host}"), **overrides
    )
    assert row["status"] == HOST_ENROLLING
    return await hosts.record_host_heartbeat(host=host)


def shared_attestation(**overrides) -> dict:
    """Exact image plus process-local capability proof for shared-live claims."""
    stamp = {
        "sandbox_runtime": "",
        "sandbox_image_digest": "sandbox@sha256:shared",
        "runner_capabilities": [
            "shared-sandbox-v1",
            shared_deployment_capability("test-deployment"),
        ],
        "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
        "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
    }
    stamp.update(overrides)
    return stamp


_DEFAULT_CLAIM_VALUE = object()


async def claim_job(
    store: Storage,
    *,
    worker_id: str,
    lease_ttl_seconds: float,
    host: str = "",
    host_credential_hash: str | object = _DEFAULT_CLAIM_VALUE,
    claim_attestation: dict | object = _DEFAULT_CLAIM_VALUE,
    expected_deployment_sha: str | None = None,
) -> dict | None:
    """Claim as an enrolled, exactly attested host unless a test overrides it."""
    credential = (
        hash_secret(f"cred-{host}")
        if host_credential_hash is _DEFAULT_CLAIM_VALUE and host
        else ("" if host_credential_hash is _DEFAULT_CLAIM_VALUE else host_credential_hash)
    )
    attestation = (
        shared_attestation() if claim_attestation is _DEFAULT_CLAIM_VALUE else claim_attestation
    )
    assert isinstance(credential, str)
    assert isinstance(attestation, dict)
    return await store.attempt_commands.claim_job(
        worker_id=worker_id,
        lease_ttl_seconds=lease_ttl_seconds,
        host=host,
        host_credential_hash=credential,
        claim_attestation=attestation,
        expected_deployment_sha=expected_deployment_sha,
    )


async def drain_epoch(hosts: PostgresHostPoolRepository, host: str = "runner-a"):
    row = await hosts.get_host(host=host)
    assert row is not None
    return row["drain_fence_epoch"]


async def age_heartbeat(db, store: Storage, host: str, *, seconds: int) -> None:
    """Push a host's last heartbeat into the past, without sleeping."""
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts "
            "SET last_heartbeat_at = NOW() - make_interval(secs => $2) "
            "WHERE host = $1",
            host,
            seconds,
        )


async def running_claim(store, host: str, **overrides) -> tuple[dict, dict]:
    """A job claimed and running on ``host`` — what earns a residency."""
    job = await create_job(store, **overrides)
    claim = await claim_job(store, worker_id=f"w-{host}", lease_ttl_seconds=60, host=host)
    assert claim is not None and claim["id"] == job["id"]
    return job, claim


async def resident_chat(
    store, host: str, hosts: PostgresHostPoolRepository
) -> tuple[dict, dict, dict]:
    """A running claim on ``host`` with the retained membership a residency lives on."""
    job, claim = await running_claim(store, host)
    await hosts.record_host_heartbeat(
        host=host,
        capabilities=["shared-sandbox-v1"],
        sandbox_image_digest="sha256:shared-image",
    )
    sandbox = await store.sandbox.reserve_thread_sandbox(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=host,
        sandbox_id=f"asbx_{job['id']}",
        container_name=f"chat-{job['id']}",
        runtime_id="claude-code",
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=claim.get("sandbox_image_digest"),
        execution_profile=job["execution_profile"],
    )
    assert sandbox is not None
    return job, claim, sandbox

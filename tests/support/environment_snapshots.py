"""Installation snapshots built, received and claimed, for the snapshot storage tests.

:func:`host` registers a host with the snapshot capability,
:func:`enable_archives` switches archive settings on, :func:`ready_snapshot`
queues, claims and completes one prebuild, and :func:`receipt` is a build's
receipt. :func:`claim` claims the next run on that host, and :func:`claim_task`
the oldest queued task on ``runner-a``. :func:`environment_binding` is the
binding a job for an environment resolves to.
"""

from __future__ import annotations

from tests.support.agent_jobs import (
    SHARED_HOST_CAPABILITIES as _SHARED_HOST_CAPABILITIES,
    claim_job as _claim_job,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.environments import job as _job, save as _save

from cloud_agent_shared.environment_snapshots import owner_hash, snapshot_object_key

IMAGE = "ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:" + "a" * 64
SOURCE = "c" * 40
LOCKFILES = {"package-lock.json": "d" * 40}


async def enable_archives(store) -> None:
    configured = await store.host_pool.set_sandbox_archive_settings(
        expected_revision=0,
        settings={
            "enabled": True,
            "region": "us-east-1",
            "kms_key_arn": (
                "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
            ),
            "expected_bucket_owner": "123456789012",
            "max_archive_bytes": 2 * 1024**3,
            "multipart_threshold_bytes": 8 * 1024**2,
            "multipart_part_bytes": 8 * 1024**2,
        },
    )
    assert configured is not None


async def host(store, slots: int = 4) -> None:
    capabilities = [*_SHARED_HOST_CAPABILITIES, "environment-snapshot-v1"]
    await store.host_pool.register_host(
        host="environment-host",
        credential_hash="credential",
        capabilities=capabilities,
        slots_total=slots,
    )
    await store.host_pool.record_host_heartbeat(
        host="environment-host", capabilities=capabilities, sandbox_image_digest=IMAGE
    )


async def environment_binding(store, pool, env) -> str:
    job = await _job(store, env)
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT environment_binding_id FROM agent_threads WHERE id=$1", job["thread_id"]
        )


def receipt(snapshot_id: str, **overrides):
    return {
        "snapshot_id": snapshot_id,
        "object_key": snapshot_object_key(owner_hash("alice"), snapshot_id),
        "version_id": "v1",
        "sha256": "e" * 64,
        "size_bytes": 1024,
        "new_layer_bytes": 900,
        "base_image": IMAGE,
        "source_sha": SOURCE,
        "lockfiles": LOCKFILES,
        "durations_ms": {"commit": 5},
        **overrides,
    }


async def claim(store):
    return await store.environments.claim_environment_run(
        "environment-host", "credential", _shared_claim_attestation()
    )


async def ready_snapshot(store, pool, monkeypatch, env=None):
    """Queue, claim and complete one prebuild; return its snapshot id and binding."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    await enable_archives(store)
    await host(store)
    env = env or await _save(store, script="npm ci")
    binding = await environment_binding(store, pool, env)
    snapshot_id = await store.environment_snapshots.queue_prebuild(
        user_id="alice", binding_id=binding, repo="org/repo", base_sha=SOURCE
    )
    run = await claim(store)
    target = await store.environment_snapshots.capture_target(run, "environment-host")
    assert target == {"snapshot_id": snapshot_id, "owner": owner_hash("alice")}
    assert await store.environment_snapshots.record_capture(
        run_id=run["id"],
        host="environment-host",
        generation=run["lease_generation"],
        receipt=receipt(snapshot_id),
    )
    return snapshot_id, binding, run


async def claim_task(store, pool, worker_id: str):
    """Claim the oldest queued task on ``runner-a``, which applied the archive settings."""
    async with pool.acquire() as conn:
        revision = await conn.fetchval(
            "SELECT sandbox_archive_revision FROM agent_runner_policy WHERE id"
        )
    capabilities = [*_SHARED_HOST_CAPABILITIES]
    if await store.host_pool.get_host(host="runner-a") is None:
        await store.host_pool.register_host(
            host="runner-a",
            credential_hash="runner-a-credential-hash",
            capabilities=capabilities,
            slots_total=8,
        )
    await store.host_pool.record_host_heartbeat(
        host="runner-a",
        credential_hash="runner-a-credential-hash",
        capabilities=capabilities,
        sandbox_image_digest="sha256:shared-image",
        sandbox_archive_settings_applied_revision=revision,
        sandbox_archive_settings_revision_reported=True,
    )
    return await _claim_job(
        store,
        worker_id=worker_id,
        lease_ttl_seconds=60,
        claim_attestation={
            **_shared_claim_attestation(),
            "runner_capabilities": capabilities,
            "sandbox_archive_settings_applied_revision": revision,
        },
    )

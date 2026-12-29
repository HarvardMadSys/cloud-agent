"""A stopped group set up to move to another host, for the restore storage tests.

:func:`enable_archives` switches archive settings on, :func:`enrol_host`
registers a host and its heartbeat, :func:`claim_on_host` claims work on it,
and :func:`reserve` and :func:`sandbox_fence` are the reservation and fence
that claim holds. :func:`settled_stopped_group` is a chat that ran a turn on
``runner-a`` and whose container stopped, and :func:`covered` is that group
with the checkpoint :func:`receipt` describes recorded for it. :func:`state`
and :func:`age_restore_failure` read and age the group's row.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from tests.support.agent_jobs import (
    SHARED_HOST_CAPABILITIES as _SHARED_HOST_CAPABILITIES,
    create_job as _create_job,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.audit import BY_ADMIN

from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_RUNTIME_PINS,
)

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage


BASE = "ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:" + "a" * 64
#: The container name :func:`reserve` gives.
CONTAINER_NAME = "freeinference-chat-restore"
_ARCHIVES = {
    "enabled": True,
    "region": "us-east-1",
    "kms_key_arn": "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000",
    "expected_bucket_owner": "123456789012",
    "max_archive_bytes": 2 * 1024**3,
    "multipart_threshold_bytes": 8 * 1024**2,
    "multipart_part_bytes": 8 * 1024**2,
}
ARCHIVE_HOST = [*_SHARED_HOST_CAPABILITIES]
#: Every shared-live host restores a group from its checkpoint.
RESTORE_HOST = ARCHIVE_HOST
#: A host row that does not say the host is shared-live, whatever its replica
#: attests: the row is the host's last word, so it restores nothing.
ROW_NOT_SHARED_LIVE = [c for c in ARCHIVE_HOST if c != SHARED_SANDBOX_CAPABILITY]


async def enable_archives(store: Storage) -> None:
    configured = await store.host_pool.set_sandbox_archive_settings(
        expected_revision=0, settings=_ARCHIVES, **BY_ADMIN
    )
    assert configured is not None and configured["revision"] == 1


async def enrol_host(store: Storage, host: str, capabilities: list[str]) -> None:
    await store.host_pool.register_host(
        host=host,
        credential_hash=f"{host}-hash",
        capabilities=capabilities,
        slots_total=8,
    )
    await store.host_pool.record_host_heartbeat(
        host=host,
        credential_hash=f"{host}-hash",
        capabilities=capabilities,
        runtime_versions=dict(SHARED_SANDBOX_RUNTIME_PINS),
        sandbox_image_digest=BASE,
        sandbox_archive_settings_applied_revision=1,
    )


async def register_again(pool: asyncpg.Pool, store: Storage, host: str) -> None:
    """A Host known for a day registers anew, and has sent no heartbeat since."""
    await pool.execute(
        "UPDATE agent_runner_hosts SET first_seen_at = NOW() - INTERVAL '1 day' WHERE host = $1",
        host,
    )
    row = await store.host_pool.register_host(
        host=host, credential_hash=f"{host}-hash", slots_total=8
    )
    assert row["last_heartbeat_at"] is None


async def claim_on_host(
    store: Storage, host: str, capabilities: list[str], **attested: Any
) -> dict | None:
    return await store.attempt_commands.claim_job(
        worker_id=f"{host}-worker",
        lease_ttl_seconds=60,
        host=host,
        host_credential_hash=f"{host}-hash",
        claim_attestation={
            **_shared_claim_attestation(),
            "sandbox_image_digest": BASE,
            "runner_capabilities": capabilities,
            "sandbox_archive_settings_applied_revision": 1,
            **attested,
        },
    )


def sandbox_fence(job: dict, claim: dict, sandbox: dict) -> dict[str, Any]:
    return {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }


async def reserve(
    store: Storage, job: dict, claim: dict, host: str, sandbox_id: str = "asbx_restore"
) -> dict:
    sandbox = await store.sandbox.reserve_thread_sandbox(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=host,
        sandbox_id=sandbox_id,
        container_name=CONTAINER_NAME,
        runtime_id="claude-code",
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=claim.get("sandbox_image_digest"),
        execution_profile=job["execution_profile"],
    )
    assert sandbox is not None
    return sandbox


async def settled_stopped_group(
    pool, store: Storage, sandbox_id: str = "asbx_restore", **created: Any
) -> tuple[dict, dict]:
    """One chat that ran a turn on ``runner-a`` and whose container stopped.

    ``created`` changes what its job is created with.
    """
    await enable_archives(store)
    await enrol_host(store, "runner-a", ARCHIVE_HOST)
    job = await _create_job(store, **created)
    claim = await claim_on_host(store, "runner-a", ARCHIVE_HOST)
    assert claim is not None and claim["id"] == job["id"]
    sandbox = await reserve(store, job, claim, "runner-a", sandbox_id)
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert residency is not None
    fence = sandbox_fence(job, claim, sandbox)
    assert await store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-aa", context_status="new"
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
        base_sha=job["base_sha"],
    )
    assert await store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="succeeded",
    )
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'stopped', idle_deadline = NULL WHERE id = $1",
            sandbox_id,
        )
    group = await store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert group is not None and group["state"] == "stopped"
    return job, group


def receipt(group: dict, job: dict, **changes: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "checkpoint_id": "c" * 32,
        "sandbox_id": group["sandbox_id"],
        "generation": group["generation"],
        "container_id": "container-aa",
        "base_image": BASE,
        "runtime_id": "claude-code",
        "version_id": "version-1",
        "sha256": "e" * 64,
        "size_bytes": 4096,
        "new_layer_bytes": 2048,
        "layer_count": 3,
        "created_at": datetime(2026, 10, 14, 12, tzinfo=UTC).isoformat(),
        "members": [
            {
                "thread_id": job["thread_id"],
                "native_session_id": "native-restore",
                "last_settled_job_id": job["id"],
                "context_status": "live",
            }
        ],
        "format_version": 1,
        "start_seq": group["start_seq"],
    }
    values.update(changes)
    values.setdefault(
        "object_key",
        checkpoint_object_key(
            sandbox_id=values["sandbox_id"],
            generation=values["generation"],
            checkpoint_id=values["checkpoint_id"],
        ),
    )
    return values


async def covered(
    pool, store: Storage, sandbox_id: str = "asbx_restore", **created: Any
) -> tuple[dict, dict]:
    job, group = await settled_stopped_group(pool, store, sandbox_id, **created)
    assert await store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=receipt(group, job)
    )
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT restore_checkpoint_id FROM agent_sandboxes WHERE id = $1",
                group["sandbox_id"],
            )
            == "c" * 32
        )
    return job, group


async def state(pool, sandbox_id: str = "asbx_restore") -> dict:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, host, generation, container_id, restore_checkpoint_id, "
            "restore_attempts, restore_attempt_id FROM agent_sandboxes WHERE id = $1",
            sandbox_id,
        )
    assert row is not None
    return dict(row)


async def age_restore_failure(pool, seconds: float, sandbox_id: str = "asbx_restore") -> None:
    """Move the group's failed restores ``seconds`` further into the past."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE agent_sandboxes
            SET last_activity_at = last_activity_at - make_interval(secs => $2),
                checkpoint_invalid_reports = (
                    SELECT COALESCE(jsonb_object_agg(key, value || jsonb_build_object(
                        'first', (value ->> 'first')::double precision - $2,
                        'last', (value ->> 'last')::double precision - $2
                    )), '{}') FROM jsonb_each(checkpoint_invalid_reports)
                )
            WHERE id = $1
            """,
            sandbox_id,
            seconds,
        )

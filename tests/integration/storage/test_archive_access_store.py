"""Real Postgres checks for what a host may reach in the archive bucket.

Each answer is read from the live rows when a host asks for a signed request,
so these follow a group, a restore, a snapshot build and a snapshot deletion
through the changes that end a host's entitlement: another host claiming the
group, the restoring attempt's lease running out, the restore finishing, a
build's lease running out or the build being cancelled, a deletion lease
passing to another host.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import expire_attempt
from tests.support.environment_snapshots import (
    claim as claim_environment_run,
    claim_task,
    enable_archives as enable_snapshot_archives,
    environment_binding,
    host as environment_host,
    ready_snapshot,
)
from tests.support.environments import save
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    ARCHIVE_HOST,
    claim_on_host,
    covered,
    enrol_host,
    reserve,
    sandbox_fence,
)

from cloud_agent_shared.environment_snapshots import owner_hash, snapshot_object_key
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

SANDBOX_SHA256 = hashlib.sha256(b"asbx_restore").hexdigest()
CHECKPOINT_KEY = checkpoint_object_key(
    sandbox_id="asbx_restore", generation=1, checkpoint_id="c" * 32
)
FIRST = hashlib.sha256(b"cloud-agent-host").hexdigest()
SECOND = hashlib.sha256(b"another-project").hexdigest()


async def test_a_hosts_first_lifecycle_namespace_is_its_own_until_it_re_enrolls(
    job_store: Storage,
):
    await enrol_host(job_store, "runner-a", ARCHIVE_HOST)
    await enrol_host(job_store, "runner-c", ARCHIVE_HOST)
    hosts = job_store.host_pool

    assert await hosts.pin_archive_namespace(host="runner-a", namespace_sha256=FIRST)
    assert await hosts.pin_archive_namespace(host="runner-a", namespace_sha256=FIRST)
    assert not await hosts.pin_archive_namespace(host="runner-a", namespace_sha256=SECOND)
    # Another host's namespace is its own: two hosts may share a project name.
    assert await hosts.pin_archive_namespace(host="runner-c", namespace_sha256=FIRST)
    assert not await hosts.pin_archive_namespace(host="runner-gone", namespace_sha256=FIRST)

    await enrol_host(job_store, "runner-a", ARCHIVE_HOST)
    assert await hosts.pin_archive_namespace(host="runner-a", namespace_sha256=SECOND)
    assert not await hosts.pin_archive_namespace(host="runner-a", namespace_sha256=FIRST)


async def test_racing_first_requests_agree_on_one_namespace(job_store: Storage):
    await enrol_host(job_store, "runner-a", ARCHIVE_HOST)
    await enrol_host(job_store, "runner-c", ARCHIVE_HOST)
    hosts = job_store.host_pool

    same = await asyncio.gather(
        *(hosts.pin_archive_namespace(host="runner-a", namespace_sha256=FIRST) for _ in range(4))
    )
    assert same == [True] * 4
    differing = await asyncio.gather(
        hosts.pin_archive_namespace(host="runner-c", namespace_sha256=FIRST),
        hosts.pin_archive_namespace(host="runner-c", namespace_sha256=SECOND),
    )
    assert sorted(differing) == [False, True]


async def test_a_host_writes_only_for_the_group_it_holds_at_its_generation(
    job_pool, job_store: Storage
):
    job, _group = await covered(job_pool, job_store)
    hosts = job_store.host_pool

    assert await hosts.holds_sandbox(host="runner-a", sandbox_sha256=SANDBOX_SHA256, generation=1)
    assert not await hosts.holds_sandbox(
        host="runner-a", sandbox_sha256=SANDBOX_SHA256, generation=2
    )
    assert not await hosts.holds_sandbox(host="runner-a", sandbox_sha256="0" * 64, generation=1)
    assert not await hosts.holds_sandbox(
        host="runner-c", sandbox_sha256=SANDBOX_SHA256, generation=1
    )

    # Another host claims the group to restore it: the generation moves with it.
    assert await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="go")
    assert await hosts.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", ARCHIVE_HOST)
    assert await claim_on_host(job_store, "runner-c", ARCHIVE_HOST) is not None
    assert not await hosts.holds_sandbox(
        host="runner-a", sandbox_sha256=SANDBOX_SHA256, generation=1
    )
    assert await hosts.holds_sandbox(host="runner-c", sandbox_sha256=SANDBOX_SHA256, generation=2)

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_state = 'deleted', deletion_discard = TRUE "
            "WHERE id = 'asbx_restore'"
        )
    assert not await hosts.holds_sandbox(
        host="runner-c", sandbox_sha256=SANDBOX_SHA256, generation=2
    )


async def test_a_checkpoint_is_read_only_by_its_restoring_host_under_a_live_lease(
    job_pool, job_store: Storage
):
    job, _group = await covered(job_pool, job_store)
    hosts = job_store.host_pool
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    # Stopped and covered, but restored by nobody yet.
    assert not await hosts.restoring_checkpoint(
        host="runner-a", key=CHECKPOINT_KEY, version_id="version-1"
    )

    assert await hosts.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", ARCHIVE_HOST)
    claim = await claim_on_host(job_store, "runner-c", ARCHIVE_HOST)
    assert claim is not None and claim["thread_sandbox"]["state"] == "restoring"

    assert await hosts.restoring_checkpoint(
        host="runner-c", key=CHECKPOINT_KEY, version_id="version-1"
    )
    for host, key, version in (
        ("runner-a", CHECKPOINT_KEY, "version-1"),
        ("runner-c", CHECKPOINT_KEY, "version-2"),
        ("runner-c", CHECKPOINT_KEY, None),
        ("runner-c", CHECKPOINT_KEY.replace("c" * 32, "f" * 32), "version-1"),
    ):
        assert not await hosts.restoring_checkpoint(host=host, key=key, version_id=version)

    # A receipt recorded without a version is read by nobody, not by a read naming none.
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandbox_checkpoints SET object_version_id = NULL")
    assert not await hosts.restoring_checkpoint(
        host="runner-c", key=CHECKPOINT_KEY, version_id=None
    )

    reserved = await reserve(job_store, follow_up, claim, "runner-c")
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **sandbox_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    # Restored: the checkpoint is no longer this host's to read.
    assert not await hosts.restoring_checkpoint(
        host="runner-c", key=CHECKPOINT_KEY, version_id="version-1"
    )


async def test_the_sql_checkpoint_key_is_the_one_the_hosts_builder_makes(
    job_pool, job_store: Storage
):
    """The key the SQL rebuilds from ``g.id`` matches ``checkpoint_object_key``, non-ASCII too.

    A sandbox id is any text of 1 to 256 characters (the reservation's
    schema and a ``TEXT`` column), and both sides hash its UTF-8 bytes: a
    mismatch would refuse every restore of such a group.
    """
    sandbox_id = "asbx_rëstore_沙盒_🧪"
    job, group = await covered(job_pool, job_store, sandbox_id)
    assert group["sandbox_id"] == sandbox_id
    key = checkpoint_object_key(sandbox_id=sandbox_id, generation=1, checkpoint_id="c" * 32)
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT object_key FROM agent_sandbox_checkpoints") == key
    # The lifecycle writes hash the same id the same way.
    assert await job_store.host_pool.holds_sandbox(
        host="runner-a",
        sandbox_sha256=hashlib.sha256(sandbox_id.encode("utf-8")).hexdigest(),
        generation=1,
    )
    assert await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="go")
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", ARCHIVE_HOST)
    claim = await claim_on_host(job_store, "runner-c", ARCHIVE_HOST)
    assert claim is not None and claim["thread_sandbox"]["state"] == "restoring"

    assert await job_store.host_pool.restoring_checkpoint(
        host="runner-c", key=key, version_id="version-1"
    )


async def test_a_restore_never_reads_a_key_its_receipt_does_not_own(job_pool, job_store: Storage):
    """A receipt recorded with another sandbox's key is not read for this restore."""
    job, _group = await covered(job_pool, job_store)
    foreign = checkpoint_object_key(sandbox_id="asbx_victim", generation=1, checkpoint_id="c" * 32)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandbox_checkpoints SET object_key = $1 WHERE id = $2", foreign, "c" * 32
        )
    assert await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="go")
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", ARCHIVE_HOST)
    claim = await claim_on_host(job_store, "runner-c", ARCHIVE_HOST)
    assert claim is not None and claim["thread_sandbox"]["state"] == "restoring"

    assert not await job_store.host_pool.restoring_checkpoint(
        host="runner-c", key=foreign, version_id="version-1"
    )


async def test_a_restore_whose_lease_ran_out_reads_nothing(job_pool, job_store: Storage):
    job, _group = await covered(job_pool, job_store)
    assert await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="go")
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", ARCHIVE_HOST)
    claim = await claim_on_host(job_store, "runner-c", ARCHIVE_HOST)
    assert claim is not None

    await expire_attempt(job_pool, job_store, claim["attempt_id"])

    assert not await job_store.host_pool.restoring_checkpoint(
        host="runner-c", key=CHECKPOINT_KEY, version_id="version-1"
    )


async def _queued_snapshot(job_pool, job_store: Storage, monkeypatch) -> str:
    """Queue one prebuild of Alice's environment; return its snapshot id."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    await enable_snapshot_archives(job_store)
    await environment_host(job_store)
    env = await save(job_store, script="npm ci")
    binding = await environment_binding(job_store, job_pool, env)
    return await job_store.environment_snapshots.queue_prebuild(
        user_id="alice", binding_id=binding, repo="org/repo", base_sha="c" * 40
    )


async def _building_snapshot(job_pool, job_store: Storage, monkeypatch):
    """Queue one prebuild and have the environment host claim its run; return both."""
    snapshot_id = await _queued_snapshot(job_pool, job_store, monkeypatch)
    run = await claim_environment_run(job_store)
    assert await job_store.environment_snapshots.capture_target(run, "environment-host")
    return snapshot_id, run


async def test_a_snapshot_is_written_only_by_the_host_building_it_for_its_owner(
    job_pool, job_store: Storage, monkeypatch
):
    snapshot_id = await _queued_snapshot(job_pool, job_store, monkeypatch)
    hosts = job_store.host_pool
    # Queued: no host builds it yet.
    assert not await hosts.building_snapshot(
        host="environment-host", owner_sha256=owner_hash("alice"), snapshot_id=snapshot_id
    )

    run = await claim_environment_run(job_store)
    assert await job_store.environment_snapshots.capture_target(run, "environment-host")

    assert await hosts.building_snapshot(
        host="environment-host", owner_sha256=owner_hash("alice"), snapshot_id=snapshot_id
    )
    assert not await hosts.building_snapshot(
        host="environment-host", owner_sha256=owner_hash("mallory"), snapshot_id=snapshot_id
    )
    assert not await hosts.building_snapshot(
        host="runner-a", owner_sha256=owner_hash("alice"), snapshot_id=snapshot_id
    )


async def test_a_snapshot_build_whose_lease_ran_out_writes_nothing(
    job_pool, job_store: Storage, monkeypatch
):
    snapshot_id, run = await _building_snapshot(job_pool, job_store, monkeypatch)
    hosts = job_store.host_pool
    assert await hosts.building_snapshot(
        host="environment-host", owner_sha256=owner_hash("alice"), snapshot_id=snapshot_id
    )

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_environment_runs SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            run["id"],
        )

    # The snapshot still reads building until the reaper fails it, but its
    # build no longer holds a lease.
    async with job_pool.acquire() as conn:
        state = await conn.fetchval(
            "SELECT state FROM agent_environment_snapshots WHERE id = $1", snapshot_id
        )
    assert state == "building"
    assert not await hosts.building_snapshot(
        host="environment-host", owner_sha256=owner_hash("alice"), snapshot_id=snapshot_id
    )


async def test_a_cancelled_snapshot_build_writes_nothing(job_pool, job_store: Storage, monkeypatch):
    snapshot_id, run = await _building_snapshot(job_pool, job_store, monkeypatch)
    hosts = job_store.host_pool
    assert await hosts.building_snapshot(
        host="environment-host", owner_sha256=owner_hash("alice"), snapshot_id=snapshot_id
    )

    await job_store.environments.cancel_environment_run("alice", run["id"])

    # The run keeps its slot and lease until its cleanup is confirmed, but a
    # cancelled build can no longer make the snapshot ready.
    async with job_pool.acquire() as conn:
        cancelled = await conn.fetchrow(
            "SELECT state, cleanup_complete, lease_expires_at > NOW() AS leased "
            "FROM agent_environment_runs WHERE id = $1",
            run["id"],
        )
    assert dict(cancelled) == {"state": "cancelled", "cleanup_complete": False, "leased": True}
    assert not await hosts.building_snapshot(
        host="environment-host", owner_sha256=owner_hash("alice"), snapshot_id=snapshot_id
    )


async def test_a_ready_snapshot_is_read_by_a_live_attempt_whose_job_may_start_from_it(
    job_pool, job_store: Storage, monkeypatch
):
    snapshot_id, _binding, _run = await ready_snapshot(job_store, job_pool, monkeypatch)
    key = snapshot_object_key(owner_hash("alice"), snapshot_id)
    hosts = job_store.host_pool
    assert not await hosts.usable_snapshot(
        host="runner-a", snapshot_id=snapshot_id, key=key, version_id="v1"
    )

    claim = await claim_task(job_store, job_pool, "w1")
    assert claim is not None

    assert await hosts.usable_snapshot(
        host="runner-a", snapshot_id=snapshot_id, key=key, version_id="v1"
    )
    for host, version in (("environment-host", "v1"), ("runner-a", "v2"), ("runner-a", None)):
        assert not await hosts.usable_snapshot(
            host=host, snapshot_id=snapshot_id, key=key, version_id=version
        )
    # A row recorded without a version is read by nobody, not by a read naming none.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_environment_snapshots SET object_version_id = NULL WHERE id = $1",
            snapshot_id,
        )
    assert not await hosts.usable_snapshot(
        host="runner-a", snapshot_id=snapshot_id, key=key, version_id=None
    )
    await expire_attempt(job_pool, job_store, claim["attempt_id"])
    assert not await hosts.usable_snapshot(
        host="runner-a", snapshot_id=snapshot_id, key=key, version_id="v1"
    )


async def test_a_snapshot_is_deleted_only_under_its_deletion_lease(
    job_pool, job_store: Storage, monkeypatch
):
    snapshot_id, _binding, _run = await ready_snapshot(job_store, job_pool, monkeypatch)
    key = snapshot_object_key(owner_hash("alice"), snapshot_id)
    hosts = job_store.host_pool
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_environment_snapshots SET state='deleting' WHERE id=$1", snapshot_id
        )
    # Not handed out yet: no host may delete it.
    assert not await hosts.deleting_snapshot(
        host="host-a", snapshot_id=snapshot_id, key=key, version_id="v1"
    )

    assert [d["snapshot_id"] for d in await job_store.environment_snapshots.deletions("host-a")]
    assert await hosts.deleting_snapshot(
        host="host-a", snapshot_id=snapshot_id, key=key, version_id="v1"
    )
    assert not await hosts.deleting_snapshot(
        host="host-b", snapshot_id=snapshot_id, key=key, version_id="v1"
    )
    assert not await hosts.deleting_snapshot(
        host="host-a", snapshot_id=snapshot_id, key=key, version_id="v2"
    )

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_environment_snapshots SET updated_at=NOW()-INTERVAL '16 minutes' "
            "WHERE id=$1",
            snapshot_id,
        )
    assert not await hosts.deleting_snapshot(
        host="host-a", snapshot_id=snapshot_id, key=key, version_id="v1"
    )

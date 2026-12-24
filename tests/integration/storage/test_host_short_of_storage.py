"""A host whose storage is below its reserve: it runs its own chats and takes no new sandbox."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.compute_resources import autoscaling_slot_member
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    BASE,
    RESTORE_HOST,
    claim_on_host,
    covered,
    enrol_host,
    settled_stopped_group,
    state,
)

from cloud_agent.application.compute_autoscale import CloudLabAutoscaler
from cloud_agent.application.host_pool_view import pool_snapshot

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

LOW = "new sandbox allocation declined: 900 MiB available"


async def _beat(store: Storage, host: str, **reported: Any) -> None:
    await store.host_pool.record_host_heartbeat(
        host=host,
        credential_hash=f"{host}-hash",
        capabilities=RESTORE_HOST,
        sandbox_image_digest=BASE,
        sandbox_archive_settings_applied_revision=1,
        **reported,
    )


async def _message(pool: Any, job: dict) -> dict:
    message = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="go on"
    )
    assert message is not None
    return message


async def test_it_serves_its_own_chats_past_new_ones(job_pool, job_store: Storage):
    job, _ = await settled_stopped_group(job_pool, job_store)
    new_chat = await create_job(job_store, task_prompt="a new chat")
    message = await _message(job_pool, job)

    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST, storage_low=True)
    assert claim is not None and claim["id"] == message["id"]
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST, storage_low=True) is None
    # The new chat was never claimed, so it goes to the first host with room.
    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST)
    assert claim is not None and claim["id"] == new_chat["id"]
    assert claim["attempt_no"] == 1


async def test_it_restores_no_chat(job_pool, job_store: Storage):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", RESTORE_HOST)

    assert await claim_on_host(job_store, "runner-c", RESTORE_HOST, storage_low=True) is None
    assert (await state(job_pool))["restore_attempts"] == 0
    claim = await claim_on_host(job_store, "runner-c", RESTORE_HOST)
    assert claim is not None and claim["id"] == message["id"]


@pytest.mark.parametrize("after", [{"new_sandbox_error": ""}, {}])
async def test_the_reason_is_shown_until_a_beat_without_it(
    job_pool, job_store: Storage, after: dict
):
    """A host of an earlier release leaves the field out, and is never held to be short."""
    await enrol_host(job_store, "runner-a", RESTORE_HOST)

    async def shown() -> str | None:
        (host,) = (await pool_snapshot(job_store.host_pool)).hosts
        return host.new_sandbox_error

    assert await shown() is None
    await _beat(job_store, "runner-a", new_sandbox_error=LOW)
    assert await shown() == LOW
    await _beat(job_store, "runner-a", **after)
    assert await shown() is None


async def test_only_turns_that_need_a_new_sandbox_wait_for_storage(job_pool, job_store: Storage):
    job, _ = await settled_stopped_group(job_pool, job_store)
    message = await _message(job_pool, job)
    new_chat = await create_job(job_store, task_prompt="a new chat")
    await job_pool.execute(
        "UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE state = 'queued'"
    )

    async def health() -> dict[str, int]:
        counts = await job_store.host_pool.queue_health(
            expected_deployment_sha="", queue_alert_after_s=600
        )
        return {name: counts[name] for name in ("queued", "unavailable", "storage_low")}

    assert await health() == {"queued": 2, "unavailable": 0, "storage_low": 0}
    await _beat(job_store, "runner-a", new_sandbox_error=LOW)
    assert await health() == {"queued": 2, "unavailable": 0, "storage_low": 1}
    needs = job_store.conversation_queries.needs_new_sandbox
    assert await needs(job_id=new_chat["id"], user_id="user-1")
    assert not await needs(job_id=new_chat["id"], user_id="another")
    assert not await needs(job_id=message["id"], user_id="user-1")

    # Another host has room.
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    assert await health() == {"queued": 2, "unavailable": 0, "storage_low": 0}


async def test_a_restore_waits_for_storage_too(job_pool, job_store: Storage):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    await enrol_host(job_store, "runner-c", RESTORE_HOST)
    await _beat(job_store, "runner-c", new_sandbox_error=LOW)
    await job_pool.execute(
        "UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE state = 'queued'"
    )
    counts = await job_store.host_pool.queue_health(
        expected_deployment_sha="", queue_alert_after_s=600
    )
    assert (counts["unavailable"], counts["storage_low"]) == (0, 1)
    assert await job_store.conversation_queries.needs_new_sandbox(
        job_id=message["id"], user_id="user-1"
    )


async def _pool_member(db, store, hosts) -> CloudLabAutoscaler:
    """``runner-a`` in a pool that may add a server at once, sized and open to claims."""
    await autoscaling_slot_member(db, store, hosts, name="runner-a")
    for statement in (
        """INSERT INTO agent_compute_connections
           (id,name,provider_id,secret_ciphertext,status)
           VALUES ('lab','CloudLab','cloudlab','ciphertext','verified'),
                  ('key','SSH','existing_ssh','ciphertext','verified')""",
        """UPDATE agent_runner_policy SET compute_defaults=
           jsonb_set(compute_defaults,'{ssh_connection_id}','"key"') WHERE id""",
        """UPDATE agent_cloudlab_autoscaling_policy
           SET max_hosts=2,connection_id='lab',scale_up_sustain_seconds=0,
               deployment_profiles=ARRAY['runner-a-route','spare-route']""",
        """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
           (deployment_profile,profile_snapshot) VALUES ('spare-route','{"id":"spare-route"}')""",
        "UPDATE agent_compute_operations SET kind='acquire'",
        "DELETE FROM agent_host_admission_holds",
    ):
        await db.execute(statement)
    return CloudLabAutoscaler(
        repository=store.compute_resources, host_pool=store.host_pool, expected_deployment_sha=""
    )


async def _reconcile(db, controller: CloudLabAutoscaler) -> None:
    """Passes until the host has applied its limit and the pool has seen that it did."""
    for _ in range(4):
        await db.execute(
            """UPDATE agent_runner_hosts SET last_heartbeat_at=NOW(),capacity_sampled_at=NOW(),
                   capacity_received_at=NOW(),slots_total=COALESCE(slots_desired,slots_total),
                   capacity_snapshot=jsonb_build_object(
                       'cpu_logical_count',16,'memory_total_bytes',68719476736)"""
        )
        await controller.reconcile()


async def _added(store) -> int:
    operations = await store.compute_resources.list_operations()
    return sum(operation["state"] == "pending" for operation in operations)


async def test_a_pool_server_short_of_storage_runs_its_chats(host_pool_db, host_pool_store, hosts):
    """Sized like the others: the pool holds no claims of it, and does not replace it."""
    db, store = host_pool_db, host_pool_store
    controller = await _pool_member(db, store, hosts)
    job, _ = await settled_stopped_group(db, store)
    message = await _message(db, job)
    await _beat(store, "runner-a", new_sandbox_error=LOW)

    await _reconcile(db, controller)

    assert not await db.fetchval("SELECT COUNT(*) FROM agent_host_admission_holds")
    runtime = (await store.compute_resources.get_cloudlab_autoscaling())["runtime"]
    (status,) = runtime["slot_status"]
    assert (status["readiness"], status["blocker_code"]) == ("ready", None)
    assert await _added(store) == 0
    claim = await claim_on_host(store, "runner-a", RESTORE_HOST, storage_low=True)
    assert claim is not None and claim["id"] == message["id"]


@pytest.mark.parametrize("waiting", ["new chat", "restore", "environment test"])
@pytest.mark.parametrize(("error", "added"), [("", 0), (LOW, 1)])
async def test_a_pool_whose_servers_are_all_short_of_storage_adds_one(
    host_pool_db, host_pool_store, hosts, waiting: str, error: str, added: int
):
    db, store = host_pool_db, host_pool_store
    controller = await _pool_member(db, store, hosts)
    job, _ = await covered(db, store)
    if waiting == "new chat":
        await create_job(store, task_prompt="a new chat")
    elif waiting == "restore":
        await db.execute("UPDATE agent_sandboxes SET state = 'cold', container_id = NULL")
        await _message(db, job)
    else:
        # It does not look at the reserve, so a server short of storage runs it.
        added = 0
        async with db.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL session_replication_role = replica")
            await conn.execute(
                "INSERT INTO agent_environment_runs "
                "(id, user_id, repo, base_sha, binding_id, execution_profile, state) "
                "VALUES ('waiting', 'user-2', 'a/b', 'sha', 'binding', 'trusted-v1', 'queued')"
            )
    await _beat(store, "runner-a", new_sandbox_error=error)

    await _reconcile(db, controller)

    assert await _added(store) == added

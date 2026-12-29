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


async def _told(store: Storage, job: dict, user_id: str = "user-1") -> bool:
    return await store.host_pool.waits_for_sandbox_storage(
        job_id=job["id"], user_id=user_id, expected_deployment_sha=""
    )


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
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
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
    assert await _told(job_store, new_chat)
    assert not await _told(job_store, new_chat, user_id="another")
    assert not await _told(job_store, message)

    # Another host has room.
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    assert await health() == {"queued": 2, "unavailable": 0, "storage_low": 0}


async def test_a_restore_waits_for_storage_too(job_pool, job_store: Storage):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await enrol_host(job_store, "runner-c", RESTORE_HOST)
    await _beat(job_store, "runner-c", new_sandbox_error=LOW)
    await job_pool.execute(
        "UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE state = 'queued'"
    )
    counts = await job_store.host_pool.queue_health(
        expected_deployment_sha="", queue_alert_after_s=600
    )
    assert (counts["unavailable"], counts["storage_low"]) == (0, 1)
    assert await _told(job_store, message)
    # Another host has room, so it only waits for a slot there.
    await enrol_host(job_store, "runner-d", RESTORE_HOST)
    assert not await _told(job_store, message)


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
        # Another chat's sandbox stays on the server.
        async with db.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL session_replication_role = replica")
            await conn.execute(
                """INSERT INTO agent_sandboxes
                   SELECT (jsonb_populate_record(g, jsonb_build_object(
                       'id', 'asbx_other', 'container_name', 'other', 'container_id', 'other',
                       'origin_thread_id', 'another'))).*
                   FROM agent_sandboxes g"""
            )
        await db.execute(
            "UPDATE agent_sandboxes SET state = 'cold', container_id = NULL WHERE id <> 'asbx_other'"
        )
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


async def _counts(store: Storage) -> tuple[int, ...]:
    seen = await store.host_pool.autoscaling_observation(expected_deployment_sha="")
    return (
        seen["runnable_new_group_jobs"],
        seen["backoff_new_group_jobs"],
        seen["unmatched_new_group_jobs"],
        seen["repeated_restores"],
    )


async def test_a_sandbox_that_several_chats_wait_for_is_restored_once(job_pool, job_store):
    job, _ = await covered(job_pool, job_store)
    await _message(job_pool, job)
    sibling = await create_job(job_store, task_prompt="another chat of the sandbox")
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL session_replication_role = replica")
        await conn.execute(
            """INSERT INTO agent_thread_sandbox_memberships
               SELECT (jsonb_populate_record(m, jsonb_build_object(
                   'thread_id', $1::text, 'resident_slot_id', NULL, 'native_session_id', NULL,
                   'last_settled_job_id', NULL, 'admitted_job_id', NULL))).*
               FROM agent_thread_sandbox_memberships m WHERE m.thread_id = $2""",
            sibling["thread_id"],
            job["thread_id"],
        )
    await job_pool.execute("UPDATE agent_sandboxes SET state = 'cold', container_id = NULL")
    await job_pool.execute("UPDATE agent_runner_hosts SET slots_total = 1, slots_used = 0")

    assert await _counts(job_store) == (1, 0, 0, 0)


async def test_a_restore_is_not_given_a_slot_of_the_host_it_left(job_pool, job_store):
    job, _ = await covered(job_pool, job_store)
    await _message(job_pool, job)
    # Its host still names the container, so only another one restores it.
    await job_pool.execute("UPDATE agent_sandboxes SET state = 'cold'")
    assert await _counts(job_store) == (1, 0, 1, 0)
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    assert await _counts(job_store) == (1, 0, 0, 0)


async def test_a_restore_that_fails_again_and_again_does_not_keep_the_pool_busy(
    job_pool, job_store
):
    job, _ = await covered(job_pool, job_store)
    await _message(job_pool, job)

    async def failed(times: int, ago: str) -> tuple[int, ...]:
        await job_pool.execute(
            f"UPDATE agent_sandboxes SET state = 'cold', container_id = NULL, "
            f"restore_attempts = $1, last_activity_at = NOW() - INTERVAL '{ago}'",
            times,
        )
        return await _counts(job_store)

    assert await failed(2, "0 seconds") == (0, 1, 0, 0)
    assert await failed(3, "0 seconds") == (0, 0, 0, 1)
    assert await failed(3, "1 day") == (0, 0, 0, 1)
    # A server is still added for it when none could try it.
    await _beat(job_store, "runner-a", new_sandbox_error=LOW)
    assert await failed(3, "1 day") == (0, 0, 1, 1)
    await _beat(job_store, "runner-a")

    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST)
    assert claim is not None
    seen = await job_store.host_pool.autoscaling_observation(expected_deployment_sha="")
    (host,) = seen["hosts"]
    assert (host["slots_used"], host["retained_groups"], host["repeated_restores"]) == (1, 1, 1)


async def test_a_pool_adds_no_server_beside_an_empty_one_short_of_storage(
    host_pool_db, host_pool_store, hosts
):
    db, store = host_pool_db, host_pool_store
    controller = await _pool_member(db, store, hosts)
    await enrol_host(store, "runner-a", RESTORE_HOST)
    await create_job(store, task_prompt="a new chat")
    await _beat(store, "runner-a", new_sandbox_error=LOW)

    await _reconcile(db, controller)

    runtime = (await store.compute_resources.get_cloudlab_autoscaling())["runtime"]
    assert runtime["last_decision"]["code"] == "server_short_of_storage"
    assert await _added(store) == 0
    await _beat(store, "runner-a")
    await _reconcile(db, controller)
    runtime = (await store.compute_resources.get_cloudlab_autoscaling())["runtime"]
    assert runtime["last_decision"]["action"] == "steady"


@pytest.mark.parametrize(("maximum", "queued"), [(2, "acquire"), (1, "retire")])
async def test_a_server_that_filled_up_after_its_chats_does_not_stop_the_pool(
    host_pool_db, host_pool_store, hosts, maximum: int, queued: str
):
    """The pool adds one, or at its maximum first releases the server that takes no chat."""
    db, store = host_pool_db, host_pool_store
    controller = await _pool_member(db, store, hosts)
    await covered(db, store)
    # The chat's sandbox left the server for its checkpoint.
    await db.execute("UPDATE agent_sandboxes SET state = 'cold', container_id = NULL")
    await db.execute(
        "UPDATE agent_cloudlab_autoscaling_policy SET max_hosts=$1, scale_down_enabled=TRUE",
        maximum,
    )
    await create_job(store, task_prompt="a new chat")
    await _beat(store, "runner-a", new_sandbox_error=LOW)

    async def pending() -> list[str]:
        operations = await store.compute_resources.list_operations()
        return [operation["kind"] for operation in operations if operation["state"] == "pending"]

    # A turn that was handed back before it had a sandbox shows nothing.
    await db.execute("UPDATE agent_attempts SET status = 'aborted'")
    await _reconcile(db, controller)
    assert await pending() == []

    await db.execute("UPDATE agent_attempts SET status = 'finished'")
    await _reconcile(db, controller)
    assert await pending() == [queued]


@pytest.mark.parametrize(
    ("status", "context", "held"),
    [
        ("finished", None, True),  # The report is best effort.
        ("finished", "lost", True),
        ("superseded", "lost", True),
        ("superseded", "new", True),
        ("aborted", None, False),
    ],
)
async def test_which_turns_show_that_a_server_had_room(
    host_pool_db, host_pool_store, hosts, status: str, context: str | None, held: bool
):
    db, store = host_pool_db, host_pool_store
    await _pool_member(db, store, hosts)
    await settled_stopped_group(db, store)
    await db.execute("UPDATE agent_attempts SET status = $1, context_status = $2", status, context)

    async def seen() -> bool:
        observed = await store.host_pool.autoscaling_observation(expected_deployment_sha="")
        (host,) = observed["hosts"]
        return host["held_sandboxes"]

    assert await seen() is held
    # Not one from before the server joined the pool, nor on a server that is no member.
    await db.execute("UPDATE agent_attempts SET started_at = NOW() - INTERVAL '1 day'")
    assert not await seen()
    await db.execute("UPDATE agent_attempts SET started_at = NOW()")
    await db.execute("UPDATE agent_cloudlab_autoscaling_members SET state = 'released'")
    assert not await seen()

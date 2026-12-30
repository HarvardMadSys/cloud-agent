"""Auto-scaling turned off while one of its servers is not taking turns yet, or not now.

The pool then adds and releases nothing, but a server it already has must not stay closed: only
an active pool used to confirm the slot limit that opens it.
"""

from __future__ import annotations

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.compute_resources import SLOT_CAPACITY, autoscaling_slot_member
from tests.support.compute_workflow import rig, run_next
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_autoscale import CloudLabAutoscaler
from cloud_agent.storage._sql.compute_admission import host_compute_admission

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

OPEN, CLOSED = (True, True), (False, False)
HOST = "serving"


async def _admission(db, host=HOST):
    async with db.acquire() as conn:
        return await host_compute_admission(conn, host)


async def _report(db, sampled="NOW()") -> None:
    """The Hosts' next heartbeat: they apply the slots asked for and report their capacity."""
    async with db.acquire() as conn:
        await conn.execute(
            f"""UPDATE agent_runner_hosts SET slots_total=COALESCE(slots_desired,slots_total),
               last_heartbeat_at=NOW(),capacity_received_at=NOW(),capacity_sampled_at={sampled},
               capacity_snapshot=jsonb_build_object(
                   'cpu_logical_count',16,'memory_total_bytes',$1::bigint)""",
            SLOT_CAPACITY["memory_total_bytes"],
        )


async def _save_policy(repo, *, enabled: bool) -> None:
    """Save the pool's settings, as an administrator does."""
    policy = (await repo.get_cloudlab_autoscaling())["policy"]
    await repo.update_cloudlab_autoscaling(
        expected_revision=policy["revision"],
        policy={**policy, "enabled": enabled},
        profile_snapshots={},
        **BY_ADMIN,
    )


def _autoscaler(repo, hosts) -> CloudLabAutoscaler:
    return CloudLabAutoscaler(
        store=partial_storage(compute_resources=repo, host_pool=hosts), expected_deployment_sha=""
    )


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_server_that_becomes_ready_after_the_pool_was_turned_off_takes_chats(
    enabled, host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    allocation_id = r.op["allocation_id"]
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_cloudlab_autoscaling_policy SET enabled=$1,min_hosts=1,max_hosts=3",
            enabled,
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members (allocation_id,deployment_profile)
               VALUES ($1,'test')""",
            allocation_id,
        )
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('lab','Fixture','fixture','ciphertext','verified'),
                      ('key','SSH','existing_ssh','ciphertext','verified')"""
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET connection_id='lab',ssh_connection_id='key'"
        )
    assert (await run_next(r))["state"] == "succeeded"
    host = (await r.repo.get_allocation(allocation_id))["hosts"][0]["host"]
    seen = []
    for _ in range(3):
        seen.append(await _admission(host_pool_db, host))
        await _report(host_pool_db)
        await _autoscaler(r.repo, hosts).reconcile()
    # Closed until its slot limit is confirmed, whether the pool is on or off.
    assert seen[0] == CLOSED
    assert await _admission(host_pool_db, host) == OPEN


async def test_a_server_held_for_a_moment_opens_again_after_the_pool_was_turned_off(
    host_pool_db, host_pool_store, hosts
):
    """One late capacity sample, as during a Host restart, and then the pool is turned off."""
    allocation_id, _ = await autoscaling_slot_member(
        host_pool_db, host_pool_store, hosts, name=HOST
    )
    repo = host_pool_store.compute_resources
    autoscaler = _autoscaler(repo, hosts)
    await autoscaler.reconcile()
    assert await _admission(host_pool_db) == OPEN
    await _report(host_pool_db, sampled="NOW()-INTERVAL '2 minutes'")
    await autoscaler.reconcile()
    assert await _admission(host_pool_db) == CLOSED

    before = await repo.get_cloudlab_autoscaling()
    await _save_policy(repo, enabled=False)
    await autoscaler.reconcile()
    assert await _admission(host_pool_db) == CLOSED
    await _report(host_pool_db)
    # A pass that read the pool while it was still on writes nothing.
    async with host_pool_db.acquire() as conn:
        sampled_at = await conn.fetchval("SELECT capacity_sampled_at FROM agent_runner_hosts")
    late = await repo.apply_cloudlab_autoscaling_slot_target(
        expected_revision=before["policy"]["revision"],
        expected_generation=before["runtime"]["generation"],
        allocation_id=allocation_id,
        host=HOST,
        target_slots=6,
        capacity_sampled_at=sampled_at,
        capacity_snapshot=SLOT_CAPACITY,
    )
    assert late == {"outcome": "refused", "blocker_code": "autoscaling_revision_conflict"}
    assert await _admission(host_pool_db) == CLOSED

    await autoscaler.reconcile()
    assert await _admission(host_pool_db) == OPEN
    # A server that serves is not closed again while the pool is off.
    await _report(host_pool_db, sampled="NOW()-INTERVAL '2 minutes'")
    await autoscaler.reconcile()
    assert await _admission(host_pool_db) == OPEN


@pytest.mark.parametrize(
    "statement",
    [
        """INSERT INTO agent_host_admission_holds (host,allocation_id,purpose,source_id,scope)
           SELECT host,allocation_id,'retirement','other','all_claims'
           FROM agent_host_admission_holds""",
        "UPDATE agent_compute_allocations SET desired_state='absent'",
        "UPDATE agent_runner_hosts SET status='draining'",
        "UPDATE agent_runner_policy SET active_host='serving'",
    ],
)
async def test_a_server_held_for_another_reason_stays_held_while_the_pool_is_off(
    host_pool_db, host_pool_store, hosts, statement
):
    """A release, one under way, an administrator's drain, and a pinned placement."""
    await autoscaling_slot_member(host_pool_db, host_pool_store, hosts, name=HOST)
    repo = host_pool_store.compute_resources
    async with host_pool_db.acquire() as conn:
        await conn.execute(statement)
    await _save_policy(repo, enabled=False)

    for _ in range(3):
        await _report(host_pool_db)
        await _autoscaler(repo, hosts).reconcile()

    assert await _admission(host_pool_db) == CLOSED

"""A pool whose only server stopped reporting, through the real stores."""

from __future__ import annotations

import pytest
from tests.support.compute_resources import autoscaling_slot_member

from cloud_agent.application.compute_autoscale import CloudLabAutoscaler

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _pool_with_a_dead_host(db, store, hosts) -> str:
    """One leased server whose Host went silent, in a pool with room and a setup for one more."""
    allocation_id, _ = await autoscaling_slot_member(db, store, hosts, name="dead")
    async with db.acquire() as conn:
        for statement in (
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('lab','CloudLab','cloudlab','ciphertext','verified'),
                      ('key','SSH','existing_ssh','ciphertext','verified')""",
            """UPDATE agent_runner_policy SET compute_defaults=
               jsonb_set(compute_defaults,'{ssh_connection_id}','"key"') WHERE id""",
            """UPDATE agent_cloudlab_autoscaling_policy
               SET min_hosts=1,max_hosts=2,connection_id='lab',
                   deployment_profiles=ARRAY['dead-route','spare-route']""",
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot) VALUES ('spare-route','{"id":"spare-route"}')""",
            "UPDATE agent_compute_operations SET kind='acquire'",
            "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW()-INTERVAL '1 hour'",
        ):
            await conn.execute(statement)
    return allocation_id


async def _pass_twice_in_sixteen_minutes(db, controller) -> None:
    """Two more passes, each eight minutes after the last: age what that one recorded."""
    for _ in range(2):
        async with db.acquire() as conn:
            await conn.execute(
                """UPDATE agent_cloudlab_autoscaling_runtime
                   SET observed_at=observed_at-INTERVAL '8 minutes',
                       slot_status=jsonb_build_array(slot_status->0 || jsonb_build_object(
                           'silent_since',
                           (slot_status->0->>'silent_since')::timestamptz-INTERVAL '8 minutes',
                           'unready_since',
                           (slot_status->0->>'unready_since')::timestamptz-INTERVAL '8 minutes'))"""
            )
        await controller.reconcile()


async def _grown(store, allocation_id) -> list[tuple[str, str]]:
    return [
        (operation["kind"], operation["state"])
        for operation in await store.compute_resources.list_operations()
        if operation["allocation_id"] != allocation_id
    ]


async def test_a_dead_only_server_is_replaced_after_its_grace(host_pool_db, host_pool_store, hosts):
    allocation_id = await _pool_with_a_dead_host(host_pool_db, host_pool_store, hosts)
    repo = host_pool_store.compute_resources
    controller = CloudLabAutoscaler(
        repository=repo, host_pool=host_pool_store.host_pool, expected_deployment_sha=""
    )

    await controller.reconcile()

    assert await _grown(host_pool_store, allocation_id) == []
    (status,) = (await repo.get_cloudlab_autoscaling())["runtime"]["slot_status"]
    assert status["readiness"] == "settling"

    await _pass_twice_in_sixteen_minutes(host_pool_db, controller)

    assert await _grown(host_pool_store, allocation_id) == [("acquire", "pending")]
    runtime = (await repo.get_cloudlab_autoscaling())["runtime"]
    assert runtime["slot_status"][0]["readiness"] == "silent"
    assert runtime["last_decision"]["action"] == "scale_up_minimum"
    assert runtime["blocker_code"] is None


async def test_a_server_whose_release_update_runs_is_not_replaced(
    host_pool_db, host_pool_store, hosts
):
    allocation_id = await _pool_with_a_dead_host(host_pool_db, host_pool_store, hosts)
    repo = host_pool_store.compute_resources
    await repo.create_operation(
        request_id="host-release",
        fingerprint="host-release",
        kind="upgrade",
        allocation_id=allocation_id,
        parameters={},
        requested_by="compute-host-release",
    )
    assert await repo.claim_operation(worker_id="worker")
    controller = CloudLabAutoscaler(
        repository=repo, host_pool=host_pool_store.host_pool, expected_deployment_sha=""
    )

    await controller.reconcile()
    await _pass_twice_in_sixteen_minutes(host_pool_db, controller)

    assert await _grown(host_pool_store, allocation_id) == []
    (status,) = (await repo.get_cloudlab_autoscaling())["runtime"]["slot_status"]
    assert status["readiness"] == "settling"

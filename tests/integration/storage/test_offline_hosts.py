"""Which hosts are offline, and which of them are silent because the service took them away."""

from __future__ import annotations

import pytest
from tests.support.compute_resources import fence, operation, resource
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all
from tests.support.host_pool import age_heartbeat, enrol

from cloud_agent.schemas.compute import RotateComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _goes_silent(db, store, hosts, host: str) -> None:
    await age_heartbeat(db, store, host, seconds=600)
    assert await hosts.reap_offline_hosts(interval_seconds=30, missed_intervals=3) == [host]


async def _own(conn, allocation_id: str) -> None:
    """Make the server one the autoscaler added."""
    await conn.execute(
        """INSERT INTO agent_cloudlab_autoscaling_members
           (allocation_id,deployment_profile,state) VALUES ($1,'route','active')""",
        allocation_id,
    )


async def test_a_host_that_came_back_or_was_removed_is_not_offline(
    host_pool_db, host_pool_store, hosts
):
    for host in ("gone", "came-back", "removed", "not-asked"):
        await enrol(host_pool_store, host, hosts=hosts)
        await _goes_silent(host_pool_db, host_pool_store, hosts, host)
    await enrol(host_pool_store, "online", hosts=hosts)
    await hosts.record_host_heartbeat(host="came-back")
    await hosts.remove_host(host="removed")

    asked = ["gone", "came-back", "removed", "online", "never-known"]
    assert await hosts.offline_hosts(hosts=asked) == {"gone": False}


async def _begins_release(store, allocation_id: str) -> None:
    """An administrator releases the server."""
    repo = store.compute_resources
    release = await operation(repo, allocation_id, "retire")
    await repo.begin_retirement(allocation_id=allocation_id, **fence(release))


async def _autoscaler_queues_release(db, store, allocation_id: str) -> None:
    async with db.acquire() as conn:
        await _own(conn, allocation_id)
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_policy
               SET enabled=TRUE,min_hosts=0,max_hosts=1,scale_down_enabled=TRUE"""
        )
    await store.compute_resources.queue_autoscale_retire(
        expected_revision=0,
        expected_generation=0,
        allocation_id=allocation_id,
        request_id="scale-down",
        fingerprint="scale-down",
        parameters={"allocation_id": allocation_id},
        requested_by="system:cloudlab-autoscaler",
        decision={"action": "scale_down_idle", "allocation_id": allocation_id},
        cooldown_seconds=60,
    )


@pytest.mark.parametrize("by", ["administrator", "autoscaler"])
async def test_a_release_is_a_reason_for_silence_only_once_the_provider_ended_the_server(
    host_pool_db, host_pool_store, hosts, by
):
    """A release may wait for long while the server runs on, with the only copy of a workspace."""
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    if by == "administrator":
        await _begins_release(host_pool_store, allocation_id)
    else:
        await _autoscaler_queues_release(host_pool_db, host_pool_store, allocation_id)
    await _goes_silent(host_pool_db, host_pool_store, hosts, "machine")
    assert await hosts.offline_hosts(hosts=["machine"]) == {"machine": False}

    await host_pool_store.compute_resources.observe_allocation(
        allocation_id=allocation_id,
        observation={"observed_state": "terminated", "scope_complete": True},
    )
    assert await hosts.offline_hosts(hosts=["machine"]) == {"machine": True}


@pytest.mark.parametrize("autoscaled", [True, False])
async def test_the_lease_end_of_an_autoscaled_server_is_part_of_the_plan(
    host_pool_db, host_pool_store, hosts, autoscaled
):
    """Nobody extends that lease. An administrator's own server may have been meant to stay."""
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    await _goes_silent(host_pool_db, host_pool_store, hosts, "machine")
    async with host_pool_db.acquire() as conn:
        if autoscaled:
            await _own(conn, allocation_id)
        assert await hosts.offline_hosts(hosts=["machine"]) == {"machine": False}
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=NOW()-INTERVAL '1 minute' WHERE id=$1",
            allocation_id,
        )

    assert await hosts.offline_hosts(hosts=["machine"]) == {"machine": autoscaled}


async def test_a_host_on_its_way_to_another_server_is_silent_by_plan_once_it_is_stopped(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    seen: dict[str, dict[str, bool]] = {}

    def looks_after(place: object, step: str) -> None:
        original = getattr(place, step)

        async def then_looks(*args, **kwargs):
            answer = await original(*args, **kwargs)
            if step not in seen:
                await _goes_silent(host_pool_db, host_pool_store, hosts, host)
                seen[step] = await hosts.offline_hosts(hosts=[host])
                await hosts.record_host_heartbeat(host=host)
            return answer

        monkeypatch.setattr(place, step, then_looks)

    looks_after(r.repo, "set_rotation_hold")
    looks_after(r.nodes, "stop")
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    # Paused for the move, the Host still runs the turns it has, so its silence is a fault.
    assert seen == {"set_rotation_hold": {host: False}, "stop": {host: True}}

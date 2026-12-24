"""A release whose confirmation was lost does not stop the auto-scaling pool."""

from __future__ import annotations

import pytest
from tests.support.compute_resources import operation, resource
from tests.support.compute_workflow import rig, run_next

from cloud_agent.application.compute_autoscale import CloudLabAutoscaler
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
from cloud_agent.schemas.compute import RetireComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _pool(db, *, minimum: int, maximum: int) -> None:
    async with db.acquire() as conn:
        for connection, provider in (("lab", "cloudlab"), ("key", "existing_ssh")):
            await conn.execute(
                """INSERT INTO agent_compute_connections
                   (id,name,provider_id,secret_ciphertext,status)
                   VALUES ($1,$1,$2,'ciphertext','verified')""",
                connection,
                provider,
            )
        await conn.execute(
            """UPDATE agent_runner_policy
               SET compute_defaults=compute_defaults||'{"ssh_connection_id":"key"}'"""
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_policy
               SET enabled=TRUE,min_hosts=$1,max_hosts=$2,connection_id='lab',
                   deployment_profiles=ARRAY['one','two','three']""",
            minimum,
            maximum,
        )
        for name in ("one", "two", "three"):
            await conn.execute(
                """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
                   (deployment_profile,profile_snapshot)
                   VALUES ($1,jsonb_build_object('id',$1::text))""",
                name,
            )


async def _member(db, allocation_id: str, profile: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members (allocation_id,deployment_profile)
               VALUES ($1,$2)""",
            allocation_id,
            profile,
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_profile_reservations SET allocation_id=$1
               WHERE deployment_profile=$2""",
            allocation_id,
            profile,
        )


async def _release_whose_answer_is_lost(r) -> dict:
    row = await r.repo.get_allocation(r.op["allocation_id"])
    retire = await r.commands.retire(
        row["id"],
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )

    async def release(ref, _intent):
        # The adapter after a timeout; its next read gets a 404.
        r.provider.inspect.side_effect = ProviderError(
            "resource_visibility_unknown", "CloudLab cannot confirm this experiment's existence"
        )
        return ProviderReceipt(outcome="unknown", resource=ref)

    r.provider.release.side_effect = release
    await run_next(r)
    return await r.repo.get_operation(retire["id"])


async def _living(db) -> int:
    async with db.acquire() as conn:
        return await conn.fetchval(
            "SELECT count(*) FROM agent_compute_allocations "
            "WHERE observed_state NOT IN ('terminated','absent')"
        )


@pytest.mark.parametrize(("maximum", "servers"), [(2, 2), (1, 1)])
async def test_the_pool_replaces_the_server_within_its_maximum(
    maximum, servers, host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    await _pool(host_pool_db, minimum=1, maximum=maximum)
    await _member(host_pool_db, r.op["allocation_id"], "one")
    retire = await _release_whose_answer_is_lost(r)
    # Still open: a 404 does not prove that the server is gone.
    assert (retire["state"], retire["step"]) == ("blocked", "releasing")
    r.provider.release.assert_awaited_once()

    autoscaler = CloudLabAutoscaler(repository=r.repo, host_pool=hosts, expected_deployment_sha="")
    for _ in range(4):
        await autoscaler.reconcile()

    assert await _living(host_pool_db) == servers
    state = await r.repo.get_cloudlab_autoscaling()
    assert state["runtime"]["blocker_code"] is None
    leaving = next(m for m in state["members"] if m["allocation_id"] == r.op["allocation_id"])
    assert (leaving["state"], leaving["release_committed"]) == ("retiring", True)
    if maximum == 1:
        decision = state["runtime"]["last_decision"]
        assert decision["code"] == "at_maximum"
        assert "has not confirmed" in decision["message"]


async def test_a_release_not_yet_committed_still_stops_the_pool(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Its server may hold chats, and an administrator has to look at it."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    await _pool(host_pool_db, minimum=1, maximum=3)
    await _member(host_pool_db, r.op["allocation_id"], "one")
    row = await r.repo.get_allocation(r.op["allocation_id"])
    await r.commands.retire(
        row["id"],
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )
    r.bootstrap.inventory.side_effect = ProviderError("remote_step_failed", "No inventory")
    assert (await run_next(r))["state"] == "blocked"

    autoscaler = CloudLabAutoscaler(repository=r.repo, host_pool=hosts, expected_deployment_sha="")
    await autoscaler.reconcile()

    assert await _living(host_pool_db) == 1
    state = await r.repo.get_cloudlab_autoscaling()
    assert state["runtime"]["blocker_code"] == "retire_blocked"


@pytest.mark.parametrize("committed", [True, False])
async def test_an_idle_server_can_go_beside_an_unconfirmed_release(
    committed, host_pool_db, host_pool_store, hosts
):
    repo = host_pool_store.compute_resources
    servers = {}
    for name in ("stays", "idle", "leaving"):
        servers[name], _, _ = await resource(host_pool_store, hosts, name=name)
    await _pool(host_pool_db, minimum=1, maximum=3)
    for name, profile in (("stays", "one"), ("idle", "two"), ("leaving", "three")):
        await _member(host_pool_db, servers[name], profile)
    retire = await operation(repo, servers["leaving"])
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_allocations SET desired_state='absent',
               release_committed_at=CASE WHEN $2 THEN NOW() END WHERE id=$1""",
            servers["leaving"],
            committed,
        )
        await conn.execute(
            "UPDATE agent_compute_operations SET state='blocked' WHERE id=$1", retire["id"]
        )
        await conn.execute("UPDATE agent_cloudlab_autoscaling_policy SET scale_down_enabled=TRUE")

    async def shrink() -> None:
        await repo.queue_autoscale_retire(
            expected_revision=0,
            expected_generation=0,
            allocation_id=servers["idle"],
            request_id="shrink",
            fingerprint="shrink",
            parameters={"allocation_id": servers["idle"]},
            requested_by="system:cloudlab-autoscaler",
            decision={"action": "scale_down_idle"},
            cooldown_seconds=60,
        )

    if committed:
        await shrink()
        assert (await repo.get_allocation(servers["idle"]))["autoscaling_member_state"] == (
            "retiring"
        )
    else:
        with pytest.raises(ValueError, match="autoscaling_operation_in_flight"):
            await shrink()

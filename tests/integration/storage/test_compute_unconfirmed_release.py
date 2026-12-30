"""A release whose confirmation was lost does not stop the auto-scaling pool."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.support.compute_resources import operation, resource
from tests.support.compute_workflow import rig, run_next
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_autoscale import CloudLabAutoscaler
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
from cloud_agent.schemas.compute import RetireComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture
def alerts(monkeypatch) -> list[dict[str, str]]:
    sent: list[dict[str, str]] = []

    async def deliver(event, details):
        assert event == "compute_operation_failing"
        sent.append(details)

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    return sent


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

    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=hosts), expected_deployment_sha=""
    )
    for _ in range(4):
        await autoscaler.reconcile()

    assert await _living(host_pool_db) == servers
    state = await r.repo.get_cloudlab_autoscaling()
    assert state["runtime"]["blocker_code"] is None
    leaving = next(m for m in state["members"] if m["allocation_id"] == r.op["allocation_id"])
    assert (leaving["state"], leaving["leaving"]) == ("retiring", True)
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

    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=hosts), expected_deployment_sha=""
    )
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


def _not_found(*_args) -> None:
    raise ProviderError("resource_visibility_unknown", "Not found, or not visible")


async def _failed_server(r, db, *, answer) -> None:
    """The provider fails the pool's first server, and ``answer`` is what its DELETE gets."""
    failed = r.observation.model_copy(update={"state": "failed", "raw_state": "failed"})
    failed.ref.config["name"] = "agent-one"
    r.provider.acquire.return_value = ProviderReceipt(
        outcome="confirmed", resource=failed.ref, observation=failed
    )
    r.provider.release.side_effect = answer
    await _pool(db, minimum=1, maximum=2)
    await _member(db, r.op["allocation_id"], "one")
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_connections (id,name,provider_id,secret_ciphertext,status)
               VALUES ('own','own','fixture','ciphertext','verified')"""
        )
        await conn.execute(
            """UPDATE agent_compute_allocations SET connection_id='own',ssh_connection_id='key',
               policy='{"enabled":true,"reason":"keep","renew_before_seconds":21600,
                        "extend_to_horizon_seconds":28800}'"""
        )


def _answer_lost(r):
    async def release(ref, _intent):
        r.provider.inspect.side_effect = _not_found
        return ProviderReceipt(outcome="unknown", resource=ref)

    return release


async def test_a_failed_server_whose_deletion_is_not_confirmed(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await _failed_server(r, host_pool_db, answer=_answer_lost(r))
    stopped = await run_next(r)
    # Still open: a 404 does not prove that the server is gone.
    assert (stopped["state"], stopped["step"]) == ("blocked", "releasing_failed")
    first = await r.repo.get_allocation(r.op["allocation_id"])
    assert first["observed_state"] not in {"terminated", "absent"}
    [alert] = alerts
    for text in (alert["reason"], stopped["message"]):
        assert f"agent-one ({first['external_id']})" in text
        assert "delete it if it is still there" in text

    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=hosts), expected_deployment_sha=""
    )
    await autoscaler.reconcile()
    state = await r.repo.get_cloudlab_autoscaling()
    # It counts as failed at once, so the pool waits its minute, and only that.
    assert state["runtime"]["blocker_code"] is None
    failures = state["runtime"]["last_decision"]["failed_servers"]
    assert failures["count"] == 1
    assert failures["reason"] == "The provider could not set up this resource"
    assert state["runtime"]["last_decision"]["code"] == "cooldown_after_failure"
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations SET result=jsonb_set(result,'{server_failed,at}',
               to_jsonb((NOW()-INTERVAL '1 hour')::text))"""
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_runtime
               SET cooldown_until=NULL,last_decision='{}'"""
        )
    for _ in range(3):
        await autoscaler.reconcile()
    assert await _living(host_pool_db) == 2
    r.provider.release.assert_awaited_once()

    # It is not renewed.
    await r.worker.reconciler.schedule()
    assert await r.repo.list_operations(kinds=["extend"]) == []
    member = (await r.repo.get_cloudlab_autoscaling())["members"][0]
    assert (member["state"], member["leaving"]) == ("retiring", True)

    # An administrator's retry reads the same and sends no second DELETE.
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "DELETE FROM agent_compute_operations WHERE allocation_id<>$1", first["id"]
        )
    await r.repo.retry_operation(r.op["id"])
    assert (await run_next(r))["state"] == "blocked"
    r.provider.release.assert_awaited_once()

    # Its lease ends: that proves it gone, and frees its place.
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_allocations SET observed_at=NOW()-INTERVAL '1 day',
               expires_at=$1,expiration_known=TRUE WHERE id=$2""",
            datetime.now(UTC) - timedelta(hours=1),
            first["id"],
        )
    await r.worker.reconciler.schedule()
    await r.worker.execute_claimed(await r.repo.claim_operation(worker_id="inspection"))
    assert await _living(host_pool_db) == 1
    [member] = [
        m
        for m in (await r.repo.get_cloudlab_autoscaling())["members"]
        if m["allocation_id"] == first["id"]
    ]
    assert member["state"] == "released"
    # Told once, and once more for the retry.
    assert len(alerts) == 2


async def test_failed_servers_not_confirmed_deleted_fill_the_pool_and_no_more(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """The provider refuses every DELETE: one alert for each server, and the maximum holds."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    refused = ProviderError("credential_invalid", "Expired")
    await _failed_server(r, host_pool_db, answer=refused)
    assert (await run_next(r))["state"] == "blocked"
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=hosts), expected_deployment_sha=""
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations SET result=jsonb_set(result,'{server_failed,at}',
               to_jsonb((NOW()-INTERVAL '1 hour')::text))"""
        )
    await autoscaler.reconcile()
    assert await _living(host_pool_db) == 2
    async with host_pool_db.acquire() as conn:
        # The second one ends the same way.
        await conn.execute(
            """UPDATE agent_compute_operations o SET state='blocked',step='releasing_failed',
               result='{"gave_up":"boot_timeout"}'||jsonb_build_object('server_failed',
                   jsonb_build_object('reason','late','at',(NOW()-INTERVAL '30 minutes')::text))
               WHERE state='pending'"""
        )
        await conn.execute("UPDATE agent_cloudlab_autoscaling_runtime SET cooldown_until=NULL")
    for _ in range(3):
        await autoscaler.reconcile()
    assert await _living(host_pool_db) == 2
    decision = (await r.repo.get_cloudlab_autoscaling())["runtime"]["last_decision"]
    assert decision["code"] == "at_maximum"
    assert "2 of them are servers whose release" in decision["message"]
    assert [alert["reason"] for alert in alerts] == ["acquire stopped: credential_invalid"]


async def test_a_committed_release_that_the_provider_refuses_alerts_once(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """The pool goes on without it, but the server still costs money."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    await _pool(host_pool_db, minimum=1, maximum=1)
    await _member(host_pool_db, r.op["allocation_id"], "one")
    row = await r.repo.get_allocation(r.op["allocation_id"])
    retire = await r.commands.retire(
        row["id"],
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )
    r.provider.release.side_effect = ProviderError("credential_invalid", "Expired")
    await run_next(r)
    assert (await r.repo.get_operation(retire["id"]))["state"] == "blocked"
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=hosts), expected_deployment_sha=""
    )
    for _ in range(3):
        await autoscaler.reconcile()
        await r.worker.reconciler.schedule()
    [alert] = alerts
    assert alert["reason"].startswith("retire stopped: credential_invalid. Look for ")
    assert await _living(host_pool_db) == 1
    state = await r.repo.get_cloudlab_autoscaling()
    assert "One of them is a server whose release" in state["runtime"]["last_decision"]["message"]


async def test_a_server_that_is_leaving_does_not_count_toward_the_minimum(
    host_pool_db, host_pool_store, hosts
):
    repo = host_pool_store.compute_resources
    servers = {}
    for name in ("idle", "failed"):
        servers[name], _, _ = await resource(host_pool_store, hosts, name=name)
    await _pool(host_pool_db, minimum=1, maximum=3)
    for name, profile in (("idle", "one"), ("failed", "two")):
        await _member(host_pool_db, servers[name], profile)
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_cloudlab_autoscaling_policy SET scale_down_enabled=TRUE")
        await conn.execute(
            """INSERT INTO agent_compute_operations
               (id,request_id,fingerprint,kind,allocation_id,state,step,parameters)
               VALUES ('gone','gone','gone','acquire',$1,'blocked','releasing_failed','{}')""",
            servers["failed"],
        )
    with pytest.raises(ValueError, match="autoscaling_minimum_capacity"):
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

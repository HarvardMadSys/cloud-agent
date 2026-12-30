"""Exercise the actual durable worker against Postgres with inert external ports."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.compute_workflow import rig, run_next
from tests.support.host_calls import listed_sandbox
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_autoscale import CloudLabAutoscaler
from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.ports.external.compute_provider import (
    ProviderReceipt,
)
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.schemas.compute import RetireComputeRequest
from cloud_agent.schemas.compute_views import ComputeServerSnapshot
from cloud_agent.storage._sql.compute_admission import host_compute_admission

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_acquisition_to_global_placement_then_release_requires_empty_sandbox_manager(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    completed = await run_next(r)
    assert completed["state"] == "succeeded", completed
    allocation = await r.repo.get_allocation(r.op["allocation_id"])
    host = allocation["hosts"][0]["host"]
    assert (await hosts.get_host(host=host))["enrolled"]
    async with host_pool_db.acquire() as conn:
        admitted, reasons = await host_compute_admission(conn, host)
    assert admitted, reasons
    assert await hosts.set_active_runner_host(host=host, **BY_ADMIN)
    assert await hosts.set_active_runner_host(host=None, **BY_ADMIN)

    async def release(ref, intent):
        assert ref.external_id == r.observation.ref.external_id
        gone = r.observation.model_copy(
            update={"state": "terminated", "raw_state": "terminated", "nodes": ()}
        )
        return ProviderReceipt(outcome="confirmed", resource=ref, observation=gone)

    r.provider.release.side_effect = release
    stopped = listed_sandbox(sandbox_id="stopped-group")
    r.sandbox_manager.listing.return_value = {"sandboxes": [stopped]}
    await r.repo.create_operation(
        request_id="retire",
        fingerprint="retire",
        kind="retire",
        allocation_id=allocation["id"],
        parameters={},
        requested_by="admin",
    )
    blocked = await run_next(r)
    assert blocked["state"] == "blocked", blocked
    r.provider.release.assert_not_awaited()
    assert (await hosts.get_host(host=host))["enrolled"]
    r.sandbox_manager.listing.return_value = {"sandboxes": []}
    await r.repo.retry_operation(blocked["id"])
    retired = await run_next(r)
    assert retired["state"] == "succeeded", retired
    assert (await r.repo.get_allocation(allocation["id"]))["release_committed_at"]
    assert not (await hosts.get_host(host=host))["enrolled"]
    r.provider.release.assert_awaited_once()


@pytest.mark.parametrize(("stops", "status"), [("deploy", "enrolling"), ("readiness", "online")])
async def test_a_setup_that_stopped_says_so_until_its_host_takes_sandboxes(
    host_pool_store, hosts, monkeypatch, stops, status
):
    """Its host is written down before the install, and reports before the last check."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    step = getattr(r.bootstrap, stops)
    works = step.side_effect
    step.side_effect = lambda _node, profile, intent, *_: BootstrapResult(
        ready=False,
        host=intent.host,
        deployment_sha=profile.deployment_sha,
        blocked_reasons=("kvm",),
    )
    stopped = await run_next(r)
    assert stopped["state"] == "blocked", stopped

    listed = ComputeServerSnapshot.model_validate(await r.commands.queries.servers())
    [server], [host] = listed.allocations, listed.hosts
    assert (host.allocation_id, host.status) == (server.id, status)
    assert (host.last_heartbeat_at is None) is (stops == "deploy")
    assert not host.allows_new_groups
    assert server.state == "ready"
    assert server.creation is not None
    assert (server.creation.id, server.creation.state) == (stopped["id"], "blocked")
    assert server.creation.can_retry
    assert [reason.code for reason in server.creation.blocked_reasons] == ["kvm"]

    step.side_effect = works
    await r.repo.retry_operation(stopped["id"])
    assert (await run_next(r))["state"] == "succeeded"
    listed = ComputeServerSnapshot.model_validate(await r.commands.queries.servers())
    assert listed.allocations[0].creation is None
    assert listed.hosts[0].allows_new_groups


async def test_receipt_survives_failed_observation_and_retry_never_creates_twice(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    from cloud_agent.ports.external.compute_provider import ProviderError

    r = await rig(host_pool_store, hosts, monkeypatch)
    r.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=r.observation.ref)
    r.provider.inspect.side_effect = ProviderError(
        "temporarily_unavailable", "unavailable", retryable=True
    )
    waiting = await run_next(r)
    assert waiting["state"] == "waiting"
    assert waiting["result"]["resource_ref"]["external_id"] == r.observation.ref.external_id
    r.provider.inspect.side_effect = None
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE id=$1", waiting["id"]
        )
    completed = await run_next(r)
    assert completed["state"] == "succeeded", completed
    r.provider.acquire.assert_awaited_once()
    r.provider.recover_acquire.assert_not_awaited()


async def test_retiring_a_server_whose_experiment_was_never_observed_deletes_it(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The provider answered the create, then the observation after it failed."""
    from cloud_agent.ports.external.compute_provider import ProviderError

    r = await rig(host_pool_store, hosts, monkeypatch)
    experiment = r.observation.ref
    r.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=experiment)
    r.provider.inspect.side_effect = ProviderError(
        "temporarily_unavailable", "unavailable", retryable=True
    )
    waiting = await run_next(r)
    assert waiting["result"]["resource_ref"]["external_id"] == experiment.external_id
    allocation = await r.repo.get_allocation(r.op["allocation_id"])
    assert allocation["external_id"] is None
    r.provider.inspect.side_effect = None
    gone = r.observation.model_copy(
        update={"state": "terminated", "raw_state": "terminated", "nodes": ()}
    )
    r.provider.release.return_value = ProviderReceipt(
        outcome="confirmed", resource=experiment, observation=gone
    )

    await r.commands.retire(
        allocation["id"],
        RetireComputeRequest(request_id="retire", expected_revision=allocation["revision"]),
        actor="admin",
    )
    retired = await run_next(r)

    assert (retired["kind"], retired["state"]) == ("retire", "succeeded"), retired
    r.provider.release.assert_awaited_once()
    assert r.provider.release.await_args.args[0].external_id == experiment.external_id
    released = await r.repo.get_allocation(allocation["id"])
    assert (released["external_id"], released["observed_state"]) == (
        experiment.external_id,
        "terminated",
    )


async def test_a_pool_member_is_not_replaced_while_its_renewal_may_be_granted(
    host_pool_db, host_pool_store
):
    """Each worker pass schedules renewals, then runs the autoscaler."""
    repo = host_pool_store.compute_resources
    policy = RenewalPolicy(enabled=True, reason="Keep the pool")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('pool-cloudlab','CloudLab','cloudlab','ciphertext','verified'),
                      ('pool-ssh','SSH','existing_ssh','ciphertext','verified')"""
        )
        # Autoscaled servers sign in with the one key every server does.
        await conn.execute(
            """UPDATE agent_runner_policy SET compute_defaults=
               jsonb_set(compute_defaults,'{ssh_connection_id}',to_jsonb($1::text))
               WHERE id""",
            "pool-ssh",
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_policy
               SET enabled=TRUE,min_hosts=1,max_hosts=2,
                   connection_id='pool-cloudlab',
                   deployment_profiles=ARRAY['route-a','route-b'],renewal_policy=$1::jsonb""",
            json.dumps(policy.model_dump(mode="json")),
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot)
               VALUES ('route-a','{"id":"route-a"}'),('route-b','{"id":"route-b"}')"""
        )
    created = await repo.create_autoscale_allocation_operation(
        expected_revision=0,
        expected_generation=0,
        request_id="pool-member",
        fingerprint="pool-member",
        name="pool member",
        parameters={},
        requested_by="system:cloudlab-autoscaler",
        decision={"action": "scale_up_minimum"},
        cooldown_seconds=0,
    )
    member = created["operation"]["allocation_id"]
    claimed = await repo.claim_operation(worker_id="workflow")
    assert await repo.finish_operation(
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="workflow",
        state="succeeded",
        step="ready",
    )
    renewals = []

    async def extend(allocation_id, request, *, actor):
        renewals.append(allocation_id)

    commands = SimpleNamespace(
        repository=repo,
        queue_inspection=AsyncMock(),
        extend=extend,
    )
    reconciler = ComputeReconciler(
        commands=commands,
        store=partial_storage(compute_resources=repo, host_pool=host_pool_store.host_pool),
        bootstrap=SimpleNamespace(),
    )
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=repo, host_pool=host_pool_store.host_pool),
        expected_deployment_sha="",
    )
    experiment = str(uuid4())
    # A lease just extended to the horizon runs down, one 30-second pass at a time.
    remaining = policy.extend_to_horizon_seconds
    while not renewals:
        remaining -= 30
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                """UPDATE agent_compute_allocations
                   SET observed_state='ready',scope_complete=TRUE,external_id=$2,
                       expiration_known=TRUE,expires_at=NOW()+make_interval(secs=>$3),
                       observed_at=NOW()
                   WHERE id=$1""",
                member,
                experiment,
                remaining,
            )
        await reconciler.schedule()
        await autoscaler.reconcile()

    assert renewals == [member]
    state = await repo.get_cloudlab_autoscaling()
    assert [(row["allocation_id"], row["moving_out"]) for row in state["members"]] == [
        (member, False)
    ]
    assert state["runtime"]["last_decision"]["action"] == "steady"

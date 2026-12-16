"""The reconciler removes a server that has ended, over the real store."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from tests.support.compute_resources import resource

from cloud_agent.application.compute_reconcile import ComputeReconciler
from cloud_agent.application.compute_resources import ComputeCommands
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import ComputeProviderRegistry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _reconciler(store, hosts) -> ComputeReconciler:
    """The reconciler over the real store, with no provider to ask and nothing to deploy."""
    repo = store.compute_resources
    commands = ComputeCommands(
        repository=repo,
        registry=ComputeProviderRegistry([]),
        secrets=ComputeSecretStore(repo, key="x" * 32),
        configuration=ComputeConfiguration(),
    )
    return ComputeReconciler(commands=commands, host_pool=hosts, bootstrap=SimpleNamespace())


async def _member_state(db, allocation_id: str) -> str | None:
    async with db.acquire() as conn:
        return await conn.fetchval(
            "SELECT state FROM agent_cloudlab_autoscaling_members WHERE allocation_id=$1",
            allocation_id,
        )


async def test_an_autoscaled_server_whose_lease_ran_out_leaves_the_pool_then_its_records_go(
    host_pool_db, host_pool_store, hosts
):
    """The read that finds it gone already released it and returned its slot.

    So removing its records changes nothing the autoscaler counts: a released
    member counts toward no limit, and the profile is free for the next one.
    """
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="expired")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state) VALUES ($1,'pool-profile','active')""",
            allocation_id,
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot,allocation_id)
               VALUES ('pool-profile','{"id":"pool-profile"}',$1)""",
            allocation_id,
        )
    repo = host_pool_store.compute_resources
    ended = datetime.now(UTC) - timedelta(minutes=5)
    # What a provider reports for a lease that ran out: gone, with its end.
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={
            "observed_state": "terminated",
            "expires_at": ended,
            "expiration_known": True,
            "scope_complete": True,
        },
    )
    server = await repo.get_allocation(allocation_id)
    assert server is not None
    assert server["expiration_known"] and server["expires_at"] == ended
    assert server["release_committed_at"] is not None
    assert await _member_state(host_pool_db, allocation_id) == "released"
    async with host_pool_db.acquire() as conn:
        assert not await conn.fetchval(
            "SELECT 1 FROM agent_cloudlab_autoscaling_profile_reservations WHERE allocation_id=$1",
            allocation_id,
        )

    await _reconciler(host_pool_store, hosts).schedule()

    assert await repo.get_allocation(allocation_id) is None
    assert await _member_state(host_pool_db, allocation_id) is None
    assert await hosts.get_host(host="expired") is None


async def test_a_server_released_before_its_lease_end_goes_an_hour_after_it_was_found_gone(
    host_pool_db, host_pool_store, hosts
):
    """A release reports no lease end, so the hour runs from the read that found it gone."""
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="released")
    repo = host_pool_store.compute_resources
    # What an acknowledged release records: gone, with no lease end.
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={
            "observed_state": "terminated",
            "expiration_known": True,
            "scope_complete": True,
        },
    )

    async def released_then_found_gone(released: int, found_gone: int) -> None:
        """Date the release commit and the read that found it gone, in minutes ago."""
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                """UPDATE agent_compute_allocations
                   SET desired_state='absent',
                       release_committed_at=NOW()-make_interval(mins => $2),
                       observed_at=NOW()-make_interval(mins => $3)
                   WHERE id=$1""",
                allocation_id,
                released,
                found_gone,
            )

    reconciler = _reconciler(host_pool_store, hosts)
    # Released two hours ago, but its provider confirmed it gone only 50 minutes ago.
    await released_then_found_gone(120, 50)
    await reconciler.schedule()
    server = await repo.get_allocation(allocation_id)
    assert server is not None and server["expires_at"] is None

    await released_then_found_gone(120, 61)
    await reconciler.schedule()

    assert await repo.get_allocation(allocation_id) is None
    assert await hosts.get_host(host="released") is None

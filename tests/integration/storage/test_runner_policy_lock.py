"""The runner policy lock, against Postgres.

A claim acts on the policy it read, so a change to the policy waits for the
claims in flight, and a claim waits for a change in flight and then reads it.
That exclusion was a ``FOR SHARE`` lock on the policy row; every share lock
taken while another was held wrote a new MultiXact to the row, and a fleet's
claims and heartbeats overlap all the time. It is an advisory lock now
(``lock_runner_policy``), which writes nothing to the row.

Both directions are asserted with the real claim and the real pin change, each
stopped mid-transaction at the compute topology fence, the lock each takes just
after the policy's.
"""

from __future__ import annotations

import asyncio

import pytest
from tests.support.agent_jobs import (
    SHARED_HOST_CAPABILITIES as _SHARED_HOST_CAPABILITIES,
    claim_job as _claim,
    create_job as _create_job,
)
from tests.support.db import waiting_on as _waiting_on

from cloud_agent.storage._sql.compute_admission import lock_compute_topology

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _enroll(store, *hosts: str) -> None:
    for host in hosts:
        await store.host_pool.register_host(
            host=host,
            credential_hash=f"{host}-credential-hash",
            capabilities=_SHARED_HOST_CAPABILITIES,
            slots_total=4,
        )
        await store.host_pool.record_host_heartbeat(
            host=host,
            capabilities=_SHARED_HOST_CAPABILITIES,
            sandbox_image_digest="sha256:shared-image",
        )


async def test_a_policy_change_waits_for_a_claim_in_flight(job_store, job_pool):
    """A claim past its policy read finishes on that policy before the change commits."""
    await _enroll(job_store, "runner-a", "runner-b")
    job = await _create_job(job_store)
    async with job_pool.acquire() as fence:
        transaction = fence.transaction()
        await transaction.start()
        await lock_compute_topology(fence, exclusive=True)
        fence_pid = await fence.fetchval("SELECT pg_backend_pid()")
        claim = asyncio.create_task(
            _claim(job_store, worker_id="w1", lease_ttl_seconds=60, host="runner-a")
        )
        # The claim holds the policy lock and waits at the fence.
        claim_pid = await _waiting_on(job_pool, fence_pid)
        change = asyncio.create_task(job_store.host_pool.set_active_runner_host(host="runner-b"))
        await _waiting_on(job_pool, claim_pid)
        assert not change.done()
        await transaction.commit()

    claimed = await asyncio.wait_for(claim, 10)
    assert claimed is not None and claimed["id"] == job["id"], "on the policy it read"
    assert await asyncio.wait_for(change, 10) is True
    assert await job_store.host_pool.active_runner_host() == "runner-b"


async def test_a_claim_during_a_policy_change_waits_and_acts_on_the_new_policy(job_store, job_pool):
    """New chats pinned to another host while this claim waited are not this host's."""
    await _enroll(job_store, "runner-a", "runner-b")
    job = await _create_job(job_store)
    async with job_pool.acquire() as fence:
        transaction = fence.transaction()
        await transaction.start()
        await lock_compute_topology(fence, exclusive=True)
        fence_pid = await fence.fetchval("SELECT pg_backend_pid()")
        change = asyncio.create_task(job_store.host_pool.set_active_runner_host(host="runner-b"))
        # The change holds the policy lock exclusively and waits at the fence.
        change_pid = await _waiting_on(job_pool, fence_pid)
        claim = asyncio.create_task(
            _claim(job_store, worker_id="w1", lease_ttl_seconds=60, host="runner-a")
        )
        await _waiting_on(job_pool, change_pid)
        assert not claim.done()
        await transaction.commit()

    assert await asyncio.wait_for(change, 10) is True
    assert await asyncio.wait_for(claim, 10) is None, "it read the pin it waited for"
    pinned = await _claim(job_store, worker_id="w2", lease_ttl_seconds=60, host="runner-b")
    assert pinned is not None and pinned["id"] == job["id"]


async def test_claims_and_heartbeats_lock_nothing_on_the_policy_row(job_store, job_pool):
    """No row lock, so overlapping ones make no MultiXact."""
    hosts = [f"runner-{index}" for index in range(6)]
    await _enroll(job_store, *hosts)
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT xmax::text FROM agent_runner_policy") == "0"

    for _ in range(3):
        await asyncio.gather(
            *(
                _claim(job_store, worker_id=f"w-{host}", lease_ttl_seconds=60, host=host)
                for host in hosts
            ),
            *(
                job_store.host_pool.record_host_heartbeat(
                    host=host,
                    credential_hash=f"{host}-credential-hash",
                    capabilities=_SHARED_HOST_CAPABILITIES,
                    sandbox_image_digest="sha256:shared-image",
                )
                for host in hosts
            ),
        )

    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT xmax::text FROM agent_runner_policy") == "0"

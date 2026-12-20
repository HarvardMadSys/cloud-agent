"""A provider read that timed out leaves the last good read standing until it ages out.

The pure rule is in tests/unit/test_compute_transient_observation.py; these run
the same rule through the database: claims, admission and a node's bootstrap.
"""

from __future__ import annotations

import pytest
from tests.support.compute_resources import operation, resource
from tests.support.host_pool import claim_job as _claim, create_job as _create_job

from cloud_agent.ports.errors import StorageConflict
from cloud_agent.storage._sql.compute_admission import host_compute_admission, lock_compute_entry

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _admission(db, host: str) -> tuple[bool, bool]:
    async with db.acquire() as conn, conn.transaction():
        await lock_compute_entry(conn)
        return await host_compute_admission(conn, host)


async def test_a_timed_out_read_keeps_new_groups_until_the_last_read_is_five_minutes_old(
    host_pool_db, host_pool_store, hosts
):
    repo = host_pool_store.compute_resources
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    await repo.record_observation_error(
        allocation_id=allocation_id, message="temporarily_unavailable"
    )
    assert await _admission(host_pool_db, "machine") == (True, True)
    await _create_job(host_pool_store)
    assert (
        await _claim(host_pool_store, worker_id="fresh", lease_ttl_seconds=90, host="machine")
        is not None
    )

    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_at=NOW()-INTERVAL '301 seconds'"
            " WHERE id=$1",
            allocation_id,
        )
    assert await _admission(host_pool_db, "machine") == (False, True)
    await _create_job(host_pool_store)
    assert (
        await _claim(host_pool_store, worker_id="aged", lease_ttl_seconds=90, host="machine")
        is None
    )


async def test_a_timed_out_read_does_not_stop_a_new_node_from_binding(
    host_pool_store,
):
    repo = host_pool_store.compute_resources
    allocation_id, node, _ = await resource(host_pool_store, name="spare")
    op = await operation(repo, allocation_id, "inspect")
    await repo.record_observation_error(allocation_id=allocation_id, message="rate_limited")
    await repo.prepare_bootstrap_binding(node_id=node["id"], host="spare", operation_id=op["id"])

    other_id, other, _ = await resource(host_pool_store, name="refused")
    other_op = await operation(repo, other_id, "inspect")
    await repo.record_observation_error(allocation_id=other_id, message="credential_invalid")
    with pytest.raises(StorageConflict):
        await repo.prepare_bootstrap_binding(
            node_id=other["id"], host="refused", operation_id=other_op["id"]
        )

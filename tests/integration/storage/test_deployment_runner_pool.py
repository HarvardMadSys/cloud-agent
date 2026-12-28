"""The rollout snapshot names the Hosts the control plane rolls forward itself."""

from __future__ import annotations

import pytest
from tests.support.queue_health import enrol_host as _host, owned_host as _owned_host

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _hosts(store, flag: str) -> set[str]:
    rows, _, _, _ = await store.host_pool.deployment_runner_pool()
    return {row["host"] for row in rows if row[flag]}


async def test_a_present_allocation_this_control_plane_installed_follows_it(job_pool, job_store):
    """Managed, or attached but installed from a profile naming a commit; never an
    observation-only import, a released allocation or a plain runner."""
    await _host(job_store, host="runner-a")
    await _owned_host(job_pool, job_store, host="compute-managed")
    observed = await _owned_host(job_pool, job_store, host="compute-observed")
    await job_pool.execute(
        "UPDATE agent_compute_allocations SET management_mode='observe' WHERE id=$1", observed
    )
    attached = await _owned_host(job_pool, job_store, host="compute-attached")
    await job_pool.execute(
        """UPDATE agent_compute_allocations
           SET provider_id='existing_ssh', mode='attach', management_mode='observe',
               deployment_profile='{"id":"profile-a","deployment_sha":"abc","source_sha256":"def"}'
           WHERE id=$1""",
        attached,
    )
    released = await _owned_host(job_pool, job_store, host="compute-released")
    await job_pool.execute(
        "UPDATE agent_compute_allocations SET release_committed_at=NOW() WHERE id=$1", released
    )

    # The observed one's profile names no commit: an observation-only import.
    assert await _hosts(job_store, "release_follows_control_plane") == {
        "compute-managed",
        "compute-attached",
    }
    assert await _hosts(job_store, "is_being_released") == {"compute-released"}

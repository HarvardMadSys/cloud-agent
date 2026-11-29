"""The rollout snapshot names the Hosts the control plane rolls forward itself."""

from __future__ import annotations

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool, store as store
from tests.integration.storage.test_queue_health import _host, _owned_host

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _follows(store) -> dict[str, bool]:
    rows, _, _, _ = await store.host_pool.deployment_runner_pool()
    return {row["host"]: row["release_follows_control_plane"] for row in rows}


async def test_a_present_allocation_this_control_plane_installed_follows_it(pool, store):
    """Managed, or attached but installed from a profile naming a commit; never an
    observation-only import, a released allocation or a plain runner."""
    await _host(store, host="runner-a")
    await _owned_host(pool, store, host="compute-managed")
    observed = await _owned_host(pool, store, host="compute-observed")
    await pool.execute(
        "UPDATE agent_compute_allocations SET management_mode='observe' WHERE id=$1", observed
    )
    attached = await _owned_host(pool, store, host="compute-attached")
    await pool.execute(
        """UPDATE agent_compute_allocations
           SET provider_id='existing_ssh', mode='attach', management_mode='observe',
               deployment_profile='{"id":"profile-a","deployment_sha":"abc","source_sha256":"def"}'
           WHERE id=$1""",
        attached,
    )
    released = await _owned_host(pool, store, host="compute-released")
    await pool.execute(
        "UPDATE agent_compute_allocations SET release_committed_at=NOW() WHERE id=$1", released
    )

    assert await _follows(store) == {
        "runner-a": False,
        "compute-managed": True,
        # Observed, and its profile names no commit: an observation-only import.
        "compute-observed": False,
        "compute-attached": True,
        "compute-released": False,
    }

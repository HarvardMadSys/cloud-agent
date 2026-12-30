"""A server's sandboxes move out before its lease ends also while a release rolls out."""

from __future__ import annotations

import pytest
from tests.integration.storage.test_compute_resources import (
    _CAPTURES,
    _RESTORES,
    _applies,
    _archives_on,
    _move_out_holds,
    resource,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.mark.parametrize(
    "other",
    [
        """runtime_versions = '{"claude-code": "0.0.1"}'""",
        "last_heartbeat_at = NOW() - INTERVAL '5 minutes'",
    ],
    ids=["another release", "restarting"],
)
async def test_the_move_does_not_wait_for_the_other_server_to_be_updated(
    host_pool_store, hosts, host_pool_db, other
):
    """The sandboxes are in their checkpoints before the lease ends, and restored after it."""
    repo = host_pool_store.compute_resources
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="leaving")
    await _archives_on(host_pool_store)
    await _applies(hosts, "leaving", _CAPTURES)
    await _applies(hosts, "target", _RESTORES, register=True)
    await host_pool_db.execute(f"UPDATE agent_runner_hosts SET {other} WHERE host = 'target'")

    assert await repo.set_move_out_hold(allocation_id=allocation_id, due=True)

    assert await _move_out_holds(host_pool_db) == ["leaving"]
    assert (await repo.move_out_report(allocation_id=allocation_id))["blocker"] is None

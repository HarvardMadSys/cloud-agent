"""An upgrade a newer control-plane release replaced is stored as cancelled, with its own reason.

Every deploy queues an upgrade for each managed Host. One still waiting when
the next deploy replaces it used to end blocked with "The Host bundle does not
match the running control-plane release", which was not why it waited. The
reconciler now finishes it as cancelled, and the store must accept that
terminal state from a fenced worker, keep the reason of its last wait and let
the newer release queue its own upgrade.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_resources import fence, operation, resource

from cloud_agent.application import compute_reconcile
from cloud_agent.application.compute_reconcile import ComputeReconciler
from cloud_agent.application.compute_setup import HostRelease
from cloud_agent.providers.compute.compute_config import ComputeConfiguration

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_QUEUED_FOR = "a" * 40
_NEWER = HostRelease(
    sha="b" * 40, digest="d" * 64, bundle=b"newer-host-bundle", path=Path("/newer.tar.gz")
)
_WAITED_FOR = {
    "code": "sandbox_manager_unreachable",
    "message": "The control plane cannot reach the Host sandbox manager",
}


async def test_a_superseded_upgrade_ends_cancelled_and_keeps_why_it_waited(
    host_pool_db, host_pool_store, monkeypatch
):
    repo = host_pool_store.compute_resources
    allocation_id, _, _ = await resource(host_pool_store, name="upgraded")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='cancelled',completed_at=NOW() "
            "WHERE allocation_id=$1 AND state NOT IN ('succeeded','failed','cancelled')",
            allocation_id,
        )
    upgrade = await operation(repo, allocation_id, "upgrade")
    assert upgrade is not None and upgrade["kind"] == "upgrade"
    assert await repo.finish_operation(
        **fence(upgrade),
        state="waiting",
        step="verifying_host",
        message=_WAITED_FOR["message"],
        result={"blocked_reasons": [_WAITED_FOR]},
        retry_after_seconds=30,
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations
               SET next_attempt_at=NOW()-INTERVAL '1 second',parameters=$2::jsonb
               WHERE id=$1""",
            upgrade["id"],
            f'{{"deployment_sha": "{_QUEUED_FOR}"}}',
        )
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed is not None and claimed["id"] == upgrade["id"]

    monkeypatch.setattr(compute_reconcile, "load_control_plane_host_release", lambda: _NEWER)
    bootstrap = SimpleNamespace(deploy=AsyncMock())
    reconciler = ComputeReconciler(
        commands=SimpleNamespace(
            repository=repo,
            configuration=ComputeConfiguration(),
            queue_inspection=AsyncMock(),
        ),
        host_pool=host_pool_store.host_pool,
        bootstrap=bootstrap,
    )
    await reconciler.execute(claimed)

    stored = await repo.get_operation(upgrade["id"])
    assert (stored["state"], stored["step"]) == ("cancelled", "superseded")
    assert stored["completed_at"] is not None
    assert stored["result"]["superseded_by"] == _NEWER.sha
    assert stored["result"]["blocked_reasons"] == [_WAITED_FOR]
    assert "retry_streak" not in stored["result"]
    bootstrap.deploy.assert_not_awaited()
    # Nothing is left in flight, so the newer release can queue its own upgrade.
    assert await repo.claim_operation(worker_id="worker") is None

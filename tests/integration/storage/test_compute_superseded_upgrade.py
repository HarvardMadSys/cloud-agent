"""Upgrades as one control-plane release replaces another, a rollback included."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_resources import fence, operation, resource
from tests.support.compute_rotation import ready_slot, rig, run_all

from cloud_agent.application import compute_reconcile
from cloud_agent.application.compute_reconcile import ComputeReconciler
from cloud_agent.application.compute_setup import HostRelease
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent_shared.shared_protocol import shared_deployment_capability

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


async def test_a_rollback_moves_the_host_back_to_the_earlier_release_once(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    _, host = await ready_slot(r, host_pool_db)
    earlier = HostRelease(
        sha="1" * 40, digest="2" * 64, bundle=b"earlier", path=Path("/earlier.tar.gz")
    )

    async def deploy(node, profile, intent, token, **_):
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runner_hosts SET capabilities=$2::jsonb,last_heartbeat_at=NOW() "
                "WHERE host=$1",
                intent.host,
                json.dumps([shared_deployment_capability(profile.deployment_sha)]),
            )
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    monkeypatch.setattr(r.nodes, "deploy", deploy)
    # The last pass runs on the release the rollback already brought back.
    for release in (earlier, _NEWER, earlier, earlier):
        monkeypatch.setattr(
            compute_reconcile, "load_control_plane_host_release", lambda release=release: release
        )
        await r.worker.reconciler.schedule()
        await run_all(r, host_pool_db)

    upgrades = await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["upgrade"])
    assert [(op["parameters"]["deployment_sha"], op["state"]) for op in upgrades] == [
        (earlier.sha, "succeeded"),
        (_NEWER.sha, "succeeded"),
        (earlier.sha, "succeeded"),
    ]
    assert (await hosts.get_host(host=host))["capabilities"] == [
        shared_deployment_capability(earlier.sha)
    ]
    allocation = await r.repo.get_allocation(r.allocation_id)
    assert allocation["deployment_profile"]["deployment_sha"] == earlier.sha

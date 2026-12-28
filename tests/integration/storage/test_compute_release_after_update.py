"""Releasing a server whose Host update reached the node but was never recorded."""

from __future__ import annotations

import pytest
from tests.support.compute_rotation import ready_slot, rig, run_all

from cloud_agent.application import compute_reconcile
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.providers.compute.host_bootstrap import SshHostBootstrap
from cloud_agent.providers.compute.release_scripts import _SAME_DEPLOYMENT
from cloud_agent.schemas.compute import RetireComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_a_server_whose_new_release_never_came_online_can_be_released(
    host_pool_db, host_pool_store, hosts, monkeypatch, tmp_path
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    on_node: dict = {}
    remote: dict = {}
    exec(_SAME_DEPLOYMENT, remote)

    async def deploy(node, profile, intent, token, **_):
        """As `_DEPLOY` does: the recipe worked, so the node carries the new release."""
        on_node.update(SshHostBootstrap._params(profile, intent)["identity"])
        return BootstrapResult(ready=True, host=host, deployment_sha=profile.deployment_sha)

    async def quiesce(node, profile, intent):
        asked = SshHostBootstrap._params(profile, intent)["identity"]
        if not remote["deployment_identity_matches"](on_node, asked):
            raise ProviderError("deployment_identity_conflict", "another deployment")
        return 0

    r.nodes.deploy, r.nodes.quiesce = deploy, quiesce
    release = compute_reconcile.HostRelease(
        sha="1" * 40, digest="2" * 64, bundle=b"x", path=tmp_path / "x"
    )
    monkeypatch.setattr(compute_reconcile, "load_control_plane_host_release", lambda: release)
    await r.worker.reconciler.schedule()
    for _ in range(4):  # The new release never sends a heartbeat with its own version.
        if (claimed := await r.repo.claim_operation(worker_id="w")) is not None:
            await r.worker.execute_claimed(claimed)
    [upgrade] = await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["upgrade"])
    assert upgrade["state"] == "waiting"
    row = await r.repo.get_allocation(r.allocation_id)
    assert on_node["deployment_sha"] == release.sha != row["deployment_profile"]["deployment_sha"]

    await r.commands.retire(
        r.allocation_id,
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)
    assert r.cloud.released == [source["external_id"]]

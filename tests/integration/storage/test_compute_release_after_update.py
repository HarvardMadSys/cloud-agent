"""Releasing a server whose Host update reached the node but was never recorded."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_rotation import ready_slot, rig, run_all

from cloud_agent.application.compute import compute_reconcile
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.providers.compute.host_bootstrap import SshHostBootstrap
from cloud_agent.schemas.compute import RetireComputeRequest

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _on_this_machine(tmp_path: Path) -> tuple[SshHostBootstrap, Path]:
    """The commands of the control plane run here, for a folder of ours; and its identity file."""
    root, programs = tmp_path / "deploy", tmp_path / "bin"
    marker = root / ".compute-identity.json"
    root.mkdir()
    programs.mkdir()
    (programs / "docker").write_text("#!/bin/sh\nexit 0\n")
    (programs / "docker").chmod(0o755)

    class Node:
        """Runs the command that the control plane sends, with this folder as the deployment's."""

        async def run(self, connection, command, **_):
            *_, script, params = shlex.split(command)
            return subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    json.dumps({**json.loads(params), "root": str(root)}),
                ],
                env={"PATH": f"{programs}:{os.environ['PATH']}"},
                capture_output=True,
                text=True,
                check=True,
                timeout=60,
            ).stdout

    return SshHostBootstrap(transport=Node(), resolver=AsyncMock()), marker


async def test_a_server_whose_new_release_never_came_online_can_be_released(
    host_pool_db, host_pool_store, hosts, monkeypatch, tmp_path
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    bootstrap, marker = _on_this_machine(tmp_path)

    async def deploy(node, profile, intent, token, **_):
        """As `_DEPLOY` does: the recipe worked, so the node carries the new release."""
        marker.write_text(json.dumps(SshHostBootstrap._params(profile, intent)["identity"]))
        return BootstrapResult(ready=True, host=host, deployment_sha=profile.deployment_sha)

    r.nodes.deploy = deploy
    r.nodes.quiesce = bootstrap.quiesce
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
    on_node = json.loads(marker.read_text())
    assert on_node["deployment_sha"] == release.sha != row["deployment_profile"]["deployment_sha"]

    await r.commands.retire(
        r.allocation_id,
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)
    assert r.cloud.released == [source["external_id"]]
    [upgrade] = await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["upgrade"])
    assert upgrade["state"] == "cancelled"


async def test_a_release_says_which_file_on_the_server_it_cannot_read(
    host_pool_db, host_pool_store, hosts, monkeypatch, tmp_path
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    bootstrap, marker = _on_this_machine(tmp_path)
    marker.touch()
    r.nodes.quiesce = bootstrap.quiesce

    await r.commands.retire(
        r.allocation_id,
        RetireComputeRequest(request_id="release", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    [retire] = await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["retire"])
    assert retire["state"] == "blocked"
    assert ".compute-identity.json" in retire["message"]
    assert r.cloud.released == []

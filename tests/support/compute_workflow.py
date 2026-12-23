"""The durable compute worker over real persistence, with inert external ports.

:func:`rig` assembles the worker against the real store and enrollment and
keeps every external effect observable, and :func:`run_next` runs its next
due operation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from cloud_agent.application.compute_reconcile import ComputeReconciler
from cloud_agent.application.compute_resources import ComputeCommands
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.external.compute_provider import (
    ComputeProvider,
    NodeObservation,
    ProviderCapabilities,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
    SshConnection,
)
from cloud_agent.ports.external.host_bootstrap import (
    BootstrapResult,
    DeploymentProfile,
    HostInventory,
)
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import (
    ComputeProviderRegistration,
    ComputeProviderRegistry,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore
from cloud_agent.workers.compute_resources import ComputeResourceWorker


async def rig(store, hosts, monkeypatch):
    """Keep external effects observable while using real persistence and enrollment."""
    resource_id = str(uuid4())
    profile = DeploymentProfile(
        id="test",
        label="Test",
        source_bundle="/test/source.tar",
        source_sha256="a" * 64,
        deployment_sha="b" * 40,
        environment_ref="stored-profile:test:environment",
    )
    ref = ResourceRef(external_id=resource_id, config={"external_id": resource_id})
    node = NodeObservation(
        provider_node_id="node-1",
        instance_identity=resource_id + ":node-1",
        display_name="lab-node",
        connection=SshConnection(
            address="192.0.2.10",
            username="test",
            credential_ref="test",
            known_hosts_ref="test:known_hosts",
        ),
    )
    observation = ResourceObservation(
        ref=ref,
        state="ready",
        raw_state="ready",
        observed_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(hours=4),
        lease_known=True,
        nodes=(node,),
        scope_complete=True,
    )
    provider = SimpleNamespace(
        capabilities=lambda: ProviderCapabilities(
            acquisition_modes=("attach", "provision"), can_extend=True, can_release=True
        ),
        acquire=AsyncMock(
            return_value=ProviderReceipt(outcome="confirmed", resource=ref, observation=observation)
        ),
        inspect=AsyncMock(return_value=observation),
        recover_acquire=AsyncMock(),
        release_unacquired=AsyncMock(),
        release=AsyncMock(),
        observation_diagnostics=ComputeProvider.observation_diagnostics,
    )
    registry = ComputeProviderRegistry(
        [ComputeProviderRegistration(id="fixture", label="Fixture", provider=provider, fields=())]
    )
    commands = ComputeCommands(
        repository=store.compute_resources,
        registry=registry,
        secrets=ComputeSecretStore(store.compute_resources, key="x" * 32),
        configuration=ComputeConfiguration(),
    )
    commands.deployment_profiles = AsyncMock(return_value={profile.id: profile})
    bootstrap = SimpleNamespace(
        inventory=AsyncMock(return_value=HostInventory(complete=True)),
        quiesce=AsyncMock(return_value=0),
    )

    async def deploy(node, profile, intent, token):
        assert token is not None
        await hosts.register_host(
            host=intent.host, credential_hash=hash_secret("host-credential"), slots_total=2
        )
        await hosts.record_host_heartbeat(host=intent.host)
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    async def readiness(node, profile, intent):
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    bootstrap.deploy = AsyncMock(side_effect=deploy)
    bootstrap.readiness = AsyncMock(side_effect=readiness)
    sandbox_manager = SimpleNamespace(
        health=AsyncMock(return_value={}), list_sandboxes=AsyncMock(return_value=[])
    )
    for module in ("compute_reconcile", "compute_retirement"):
        monkeypatch.setattr(
            f"cloud_agent.application.{module}.sandbox_manager_for_host",
            lambda host: sandbox_manager,
        )
    reconciler = ComputeReconciler(commands=commands, host_pool=hosts, bootstrap=bootstrap)
    request_id = str(uuid4())
    op = await store.compute_resources.create_allocation_operation(
        request_id=request_id,
        fingerprint=request_id,
        kind="acquire",
        requested_by="admin",
        parameters={},
        allocation={
            "name": "test",
            "provider_id": "fixture",
            "mode": "provision",
            "management_mode": "manage",
            "lease_managed": True,
            "release_supported": True,
            "deployment_profile": profile.model_dump(mode="json"),
        },
    )
    return SimpleNamespace(
        repo=store.compute_resources,
        worker=ComputeResourceWorker(reconciler, autoscaler=AsyncMock()),
        commands=commands,
        op=op,
        provider=provider,
        bootstrap=bootstrap,
        sandbox_manager=sandbox_manager,
        observation=observation,
    )


async def run_next(rig):
    claimed = await rig.repo.claim_operation(worker_id="workflow")
    assert claimed is not None
    await rig.worker.execute_claimed(claimed)
    return await rig.repo.get_operation(claimed["id"])

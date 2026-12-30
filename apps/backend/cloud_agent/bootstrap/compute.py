"""Assemble the optional administrator compute surface and its worker."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.application.cloudlab_inventory import CloudLabNodeInventory
from cloud_agent.application.compute_autoscale import CloudLabAutoscaler
from cloud_agent.application.compute_reconcile import ComputeReconciler
from cloud_agent.application.compute_resources import ComputeCommands
from cloud_agent.application.compute_setup import AutomaticComputeSetup
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretResolver, ComputeSecretStore
from cloud_agent.providers.compute.host_bootstrap import SshHostBootstrap
from cloud_agent.providers.compute.setup_tunnels import SshTunnelSetup
from cloud_agent.providers.compute.ssh import OpenSshTransport
from cloud_agent.workers.compute_resources import ComputeResourceWorker

if TYPE_CHECKING:
    import httpx

    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.storage.assembly import Storage


def build_compute_runtime(
    *,
    repository: ComputeResourceRepository,
    store: Storage,
    http: httpx.AsyncClient,
) -> tuple[ComputeCommands, ComputeResourceWorker]:
    """Compose adapters outside the Host and HTTP layers."""
    secrets = ComputeSecretStore(repository)
    resolver = ComputeSecretResolver(secrets)
    transport = OpenSshTransport(resolver)
    registry = build_registry(resolver=resolver, transport=transport, client=http)
    automatic_setup = AutomaticComputeSetup(
        repository=repository,
        secrets=secrets,
        resolver=resolver,
        tunnels=SshTunnelSetup(transport=transport),
    )
    bootstrap = SshHostBootstrap(transport=transport, resolver=resolver)
    commands = ComputeCommands(
        repository=repository,
        registry=registry,
        secrets=secrets,
        automatic_setup=automatic_setup,
        cloudlab_inventory=CloudLabNodeInventory(client=http),
        bootstrap=bootstrap,
    )
    reconciler = ComputeReconciler(commands=commands, store=store, bootstrap=bootstrap)
    autoscaler = CloudLabAutoscaler(repository=repository, store=store)
    return commands, ComputeResourceWorker(reconciler, autoscaler=autoscaler)

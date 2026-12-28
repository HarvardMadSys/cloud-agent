"""Whether a server that a move replaces still has its Host's files, as the server itself says.

Until the move is over, its replacement holds a copy of them. That copy may be deleted only when the
old server shows the originals, or when an administrator has confirmed the deletion.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.ports.external.compute_provider import NodeObservation, ProviderError
from cloud_agent.ports.external.host_bootstrap import BootstrapIntent, DeploymentProfile
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

if TYPE_CHECKING:
    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.ports.external.host_bootstrap import HostBootstrap


def node_observation(node: dict[str, Any]) -> NodeObservation:
    """A stored node, as the provider reported it."""
    return NodeObservation(
        provider_node_id=node["provider_node_id"],
        instance_identity=node["instance_identity"],
        display_name=node["name"],
        connection=node.get("connection") or None,
    )


def bootstrap_intent(
    operation: dict[str, Any], allocation: dict[str, Any], node: dict[str, Any]
) -> BootstrapIntent:
    """Which Host to deploy on the node, and in which namespace."""
    # A node that took a Host over keeps that Host's name and namespace.
    return BootstrapIntent(
        operation_id=operation["id"],
        allocation_id=allocation["id"],
        node_id=node["id"],
        host=allocation.get("slot_host") or "compute-" + node["id"].replace("-", ""),
        namespace=allocation.get("slot_namespace"),
    )


async def missing_containers(
    repository: ComputeResourceRepository,
    bootstrap: HostBootstrap,
    operation: dict[str, Any],
    allocation: dict[str, Any],
) -> set[str] | None:
    """Ask the old server over SSH which sandboxes recorded on it have no container there.

    None when it did not give a complete answer.
    """
    slot = operation["result"]["slot"]
    node = next(node for node in allocation["nodes"] if node["id"] == slot["node_id"])
    recorded = await repository.recorded_containers(host=slot["host"])
    try:
        found = await bootstrap.inventory(
            node_observation(node),
            DeploymentProfile.model_validate(allocation["deployment_profile"]),
            bootstrap_intent(operation, allocation, node),
        )
    except (ProviderError, ComputeSecretError):
        return None
    return recorded - set(found.container_ids) if found.complete else None


async def source_holds_files(
    repository: ComputeResourceRepository,
    bootstrap: HostBootstrap,
    operation: dict[str, Any],
    allocation: dict[str, Any],
) -> bool:
    """Whether the old server lists the container of each sandbox recorded on it."""
    return await missing_containers(repository, bootstrap, operation, allocation) == set()


async def containers_to_keep(
    repository: ComputeResourceRepository,
    bootstrap: HostBootstrap,
    operation: dict[str, Any],
    allocation: dict[str, Any],
) -> list[str]:
    """The containers that the next copy must not delete on the replacement.

    Asked before the old Host stops, since Docker answers. A server that gives no complete answer
    may have lost any of them. Naming one that it still has changes nothing.
    """
    result = operation["result"]
    before = result.get("keep_containers") or []
    if result.get("source_stopping"):
        # An earlier run asked, and Docker may be stopped by now.
        return before
    missing = await missing_containers(repository, bootstrap, operation, allocation)
    recorded = await repository.recorded_containers(host=result["slot"]["host"])
    if missing is None:
        return sorted(recorded)
    # Not one that was deleted on purpose since an earlier copy.
    return sorted(recorded & (missing | set(before)))

"""Read-only server inventory and lifecycle capabilities from database snapshots."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_creation_progress import CREATION_PATIENCE_SECONDS
from cloud_agent.domain.compute import (
    CONNECTION_REJECTED,
    CREDENTIAL_REJECTED_REASON,
    OBSERVATION_FRESH_SECONDS,
    REJECTED_RECHECK_SECONDS,
    observation_error_blocks,
)
from cloud_agent.schemas.compute import RenewalPolicy

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.ports.external.compute_provider import ProviderCapabilities
    from cloud_agent.providers.compute.compute_registry import ComputeProviderRegistry
    from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore


def _failed_read_reason(
    row: dict[str, Any], provider: str, now: datetime | None
) -> dict[str, str] | None:
    """Say why new sandboxes wait on a server whose provider reads are failing.

    Reads repeat on their own, so the reason names who is failing and what
    waits, not an action. A provider that missed one read while the last good
    one is still fresh stops nothing, so it is not reported.
    """
    error = row.get("observation_error")
    if not error or row.get("observed_state") in {"terminated", "absent"}:
        return None
    # A server still being created runs no sandboxes, so a missed read waits
    # as long as its creation does (compute_creation_progress), counted from
    # its creation when it has never been read.
    serving = row.get("observed_state") in {"ready", "active", "running"}
    if not observation_error_blocks(error):
        since = row.get("observed_at") or (None if serving else row.get("created_at"))
        age = (now or datetime.now(UTC)) - since if since else None
        patience = OBSERVATION_FRESH_SECONDS if serving else CREATION_PATIENCE_SECONDS
        if age is not None and age.total_seconds() <= patience:
            return None
    # An existing server is read over SSH, so the machine itself answers.
    ssh = row["provider_id"] == "existing_ssh"
    if not observation_error_blocks(error):
        message = f"{'This server' if ssh else provider} is not answering. Cloud Agent keeps " + (
            "retrying, and new sandboxes wait until it answers."
            if serving
            else "retrying, and the server is set up once it answers."
        )
    else:
        message = (
            f"The last status read from {'this server' if ssh else provider} failed. Cloud "
            "Agent keeps retrying, and new sandboxes wait until a read succeeds."
        )
    return {"code": "observation_stale", "message": message}


class ServerQueries:
    """Compose resource and Host observations without contacting any provider."""

    def __init__(
        self,
        repository: ComputeResourceRepository,
        registry: ComputeProviderRegistry,
        secrets: ComputeSecretStore,
        *,
        observation_seconds: int | Callable[[], int],
    ) -> None:
        self.repository = repository
        self.registry = registry
        self.secrets = secrets
        self.observation_seconds = observation_seconds

    async def servers(self) -> dict[str, Any]:
        """Read inventory from one database snapshot; never refresh cloud APIs here."""
        inventory = await self.repository.server_inventory()
        now = inventory.get("observed_at")
        inventory["allocations"] = [
            self.allocation_view(row, now=now) for row in inventory["allocations"]
        ]
        return inventory

    def _lifecycle_actions(
        self,
        row: dict[str, Any],
        caps: ProviderCapabilities,
        actions: list[str],
        reasons: list[dict[str, str]],
        *,
        autoscaling_owned: bool,
    ) -> None:
        """Add the lifecycle actions a live, capable allocation supports, or why not."""
        if caps.can_extend and not autoscaling_owned:
            actions.append("policy")
        if autoscaling_owned:
            reasons.append(
                {
                    "code": "autoscaling_managed",
                    "message": "Renewal policy and node replacement are managed by autoscaling.",
                }
            )
        if row.get("management_mode") == "manage" and self.secrets.configured:
            # A rejected account's credential is refused: renewal and node
            # replacement wait for a working one (the reason says so).
            if (
                row.get("external_id")
                and caps.can_extend
                and row.get("connection_status") != CONNECTION_REJECTED
            ):
                actions.append("extend")
            if caps.can_release and row.get("deployment_profile"):
                actions.append("retire")
            elif caps.can_release:
                reasons.append(
                    {
                        "code": "inventory_unavailable",
                        "message": "Attach a deployment profile and configured SSH connection before release.",
                    }
                )
        else:
            reasons.append(
                {"code": "unmanaged_scope", "message": "Resource lifecycle is not managed."}
            )

    def allocation_view(
        self, row: dict[str, Any], *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Project supported actions and distinguish current resource observations."""
        entry = self.registry.entries.get(row["provider_id"])
        caps = entry.provider.capabilities() if entry else None
        reasons: list[dict[str, str]] = []
        # Removal is local inventory cleanup and remains available when the
        # provider or credentials are unavailable. Dependencies and provider
        # submission journals are checked transactionally when it is applied.
        actions: list[str] = ["remove"]
        autoscaling_owned = bool(row.get("autoscaling_owned"))
        terminal = row.get("observed_state") in {"terminated", "absent"} or bool(
            row.get("release_committed_at")
        )
        if not entry:
            reasons.append(
                {"code": "provider_unavailable", "message": "Provider is not configured."}
            )
        # While the provider refuses the account's credential, reads slow to
        # hourly and renewals wait. That cause comes before the stale
        # observation it leads to, because a server's card shows its first
        # reason.
        rejected = row.get("connection_status") == CONNECTION_REJECTED
        if rejected and not terminal:
            reasons.append(dict(CREDENTIAL_REJECTED_REASON))
        stale = _failed_read_reason(row, entry.label if entry else row["provider_id"], now)
        if stale is not None:
            reasons.append(stale)
        if not terminal and caps:
            self._lifecycle_actions(
                row, caps, actions, reasons, autoscaling_owned=autoscaling_owned
            )
        hosts = row.get("hosts") or []
        policy = RenewalPolicy.model_validate(row.get("policy") or {})
        rotation: dict[str, Any] | None = row.get("rotation") or None
        moving = rotation is not None and rotation["state"] not in {
            "succeeded",
            "failed",
            "cancelled",
        }
        if (
            "retire" in actions
            and row.get("mode") == "provision"
            and caps is not None
            and "provision" in caps.acquisition_modes
            and (row.get("configuration") or {}).get("host_key_source") == "registration"
            and policy.node_types
            and len(hosts) == 1
            and not moving
            and not autoscaling_owned
            and not rejected
        ):
            actions.append("rotate")
        nodes = [
            {
                "id": node["id"],
                "name": node["name"],
                "address": (node.get("connection") or {}).get("address"),
                "port": (node.get("connection") or {}).get("port"),
                "username": (node.get("connection") or {}).get("username"),
                "hosts": [
                    host["host"] for host in hosts if host.get("compute_node_id") == node["id"]
                ],
            }
            for node in row.get("nodes", [])
        ]
        configuration = row.get("configuration") or {}
        ssh_host_key_policy: str | None = None
        if row["provider_id"] in {"cloudlab", "chameleon"}:
            if configuration.get("host_key_source") == "registration":
                ssh_host_key_policy = "registration"
            else:
                # Anything else trusts the allocation's known-hosts file.
                ssh_host_key_policy = "known_hosts"
        return {
            "id": row["id"],
            "name": row["name"],
            "provider_id": row["provider_id"],
            # IDs link the admin-only credential editor; transport secrets and
            # the rest of provider configuration remain private.
            "connection_id": row.get("connection_id"),
            "ssh_connection_id": row.get("ssh_connection_id"),
            "sandbox_storage_path": (
                (row.get("deployment_profile") or {}).get("sandbox_storage_path")
                or (row.get("deployment_profile") or {}).get("data_mount")
            ),
            "ssh_host_key_policy": ssh_host_key_policy,
            "state": row.get("observed_state", "unknown"),
            "external_id": row.get("external_id"),
            "expires_at": row.get("expires_at"),
            "expiration_known": row.get("expiration_known", False),
            "observed_at": row.get("observed_at"),
            "check_interval_seconds": (
                (
                    REJECTED_RECHECK_SECONDS
                    if rejected
                    else self.observation_seconds()
                    if callable(self.observation_seconds)
                    else self.observation_seconds
                )
                if not terminal and row.get("external_id") and entry and self.secrets.configured
                else None
            ),
            "policy": policy.model_dump(),
            "created_at": row.get("created_at"),
            # A replacement node took this Host over from that allocation.
            "predecessor_id": row.get("predecessor_id"),
            "rotation": self._rotation_view(
                row, policy, rotation, autoscaling_owned=autoscaling_owned
            ),
            "revision": row["revision"],
            "management_mode": row.get("management_mode", "observe"),
            "desired_state": row.get("desired_state", "present"),
            "allowed_actions": actions,
            "blocked_reasons": reasons,
            "nodes": nodes,
        }

    @staticmethod
    def _rotation_view(
        row: dict[str, Any],
        policy: RenewalPolicy,
        rotation: dict[str, Any] | None,
        *,
        autoscaling_owned: bool,
    ) -> dict[str, Any]:
        """When the node is next renewed or replaced, and how the last move went."""
        expires, created = row.get("expires_at"), row.get("created_at")
        decide_at = (
            expires - timedelta(seconds=policy.renew_before_seconds)
            if policy.enabled and isinstance(expires, datetime)
            else None
        )
        replace_after = (
            created + timedelta(seconds=policy.max_node_age_seconds)
            if policy.rotation_enabled and not autoscaling_owned and isinstance(created, datetime)
            else None
        )
        return {
            "enabled": policy.rotation_enabled and not autoscaling_owned,
            "decide_at": decide_at,
            "replace_after": replace_after,
            "last": None
            if rotation is None
            else {
                key: rotation.get(key)
                for key in ("id", "state", "step", "message", "updated_at", "completed_at")
            },
        }

    async def retirement_impact(self, allocation_id: str) -> dict[str, Any]:
        """Display the full affected scope without connection or credential metadata."""
        impact = await self.repository.retirement_impact(allocation_id)
        entry = self.registry.entries.get(impact.get("provider_id", ""))
        can_retire = (
            entry is not None
            and entry.provider.capabilities().can_release
            and impact.get("management_mode") == "manage"
            and impact.get("deployment_profile_configured")
            and not impact.get("release_committed")
            and self.secrets.configured
        )
        nodes = [
            {
                "id": node["id"],
                "name": node["name"],
                "hosts": [
                    host["host"]
                    for host in impact["hosts"]
                    if host.get("compute_node_id") == node["id"]
                ],
            }
            for node in impact["nodes"]
        ]
        return {
            "allocation_id": allocation_id,
            "revision": impact["revision"],
            "nodes": nodes,
            "hosts": [host["host"] for host in impact["hosts"]],
            "active_attempts": impact["active_attempts"],
            "retained_groups": len(impact["retained_groups"]),
            "global_active_host": impact["global_active_host"],
            "allowed_actions": ["retire"] if can_retire else [],
            "blocked_reasons": [
                {"code": code, "message": code.replace("_", " ")}
                for code in impact["blocked_reasons"]
            ],
        }

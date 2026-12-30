"""Read-only server inventory and lifecycle capabilities from database snapshots."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_creation_progress import CREATION_PATIENCE_SECONDS
from cloud_agent.domain.compute import (
    CONNECTION_REJECTED,
    CREDENTIAL_REJECTED_REASON,
    NOT_SET_UP_HERE_REASON,
    OBSERVATION_FRESH_SECONDS,
    acquisition_absence_confirmable,
    autoscaling_acquire_can_cancel,
    autoscaling_operation_is_terminal,
    autoscaling_retirement_needs_settlement,
    observation_error_blocks,
    public_operation,
    rejected_recheck_seconds,
    rotation_needs_source,
    rotation_outlived_source,
    rotation_stuck,
)
from cloud_agent.domain.compute_values import RenewalPolicy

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

    Missing one read while the last good one is still fresh stops nothing.
    """
    error = row.get("observation_error")
    if not error or row.get("observed_state") in {"terminated", "absent"}:
        return None
    # One still being created runs no sandboxes: it waits as long as its creation does.
    serving = row.get("observed_state") == "ready"
    if not observation_error_blocks(error):
        since = row.get("observed_at") or (None if serving else row.get("created_at"))
        age = (now or datetime.now(UTC)) - since if since else None
        patience = OBSERVATION_FRESH_SECONDS if serving else CREATION_PATIENCE_SECONDS
        if age is not None and age.total_seconds() <= patience:
            return None
    ssh = row["provider_id"] == "existing_ssh"
    if not observation_error_blocks(error) and error != "internal_error":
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


def _extendable_from(row: dict[str, Any], caps: ProviderCapabilities | None) -> dict[str, Any]:
    """From when the provider extends the lease, where it does so only near the end."""
    expires = row.get("expires_at")
    if caps is None or caps.extends_within_seconds is None or not isinstance(expires, datetime):
        return {}
    return {"extendable_from": expires - timedelta(seconds=caps.extends_within_seconds)}


def operation_projection(row: dict[str, Any], allocation: dict[str, Any] | None) -> dict[str, Any]:
    """Check the irreversible boundary before advertising cancellation."""
    result = public_operation(
        row, release_committed=bool(allocation and allocation.get("release_committed_at"))
    )
    if (
        row["kind"] == "acquire"
        and row["state"] == "unknown"
        and allocation
        and not allocation.get("external_id")
        and not row.get("result", {}).get("resource_ref")
    ):
        result["allowed_actions"].append("resolve")
    if acquisition_absence_confirmable(row, allocation):
        result["allowed_actions"].append("confirm_absent")
    if autoscaling_operation_is_terminal(row, allocation):
        result["allowed_actions"] = [
            action for action in result["allowed_actions"] if action not in {"retry", "cancel"}
        ]
    elif autoscaling_retirement_needs_settlement(row, allocation):
        result["allowed_actions"] = [
            action for action in result["allowed_actions"] if action != "cancel"
        ]
    if autoscaling_acquire_can_cancel(row, allocation):
        result["allowed_actions"].append("cancel")
    if (
        allocation
        and allocation.get("release_committed_at")
        and row["kind"] not in {"retire", "inspect", "discard"}
    ):
        # The dispatcher claims no ordinary mutation after release.
        result["allowed_actions"] = ["cancel"] if rotation_outlived_source(row, allocation) else []
    return result


def _creation_view(row: dict[str, Any], *, terminal: bool) -> dict[str, Any] | None:
    """How the server's creation stands, for as long as somebody may still have to act on it."""
    creation: dict[str, Any] | None = row.get("creation")
    if creation is None or terminal or creation["state"] == "succeeded":
        return None
    if row.get("desired_state") == "absent":
        # Its release is asked for, and nothing is created meanwhile.
        return None
    if creation["kind"] == "import" and row.get("observed_state") == "ready":
        # An import only reads the server, and a later read has done it.
        return None
    shown = operation_projection(creation, row)
    return {
        **{key: shown[key] for key in ("id", "kind", "state", "message", "blocked_reasons")},
        "can_retry": "retry" in shown["allowed_actions"],
    }


class ServerQueries:
    """Compose resource and Host observations without contacting any provider."""

    def __init__(
        self,
        repository: ComputeResourceRepository,
        registry: ComputeProviderRegistry,
        secrets: ComputeSecretStore,
        *,
        observation_seconds: Callable[[], int],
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
            if (
                row.get("external_id")
                and caps.can_extend
                and row.get("connection_status") != CONNECTION_REJECTED
            ):
                actions.append("extend")
            if caps.can_release and row.get("deployment_profile"):
                actions.append("retire")
            elif caps.can_release and row.get("external_id"):
                reasons.append(dict(NOT_SET_UP_HERE_REASON))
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
        # Local cleanup, so it needs no provider; its guards run when it is applied.
        actions: list[str] = ["remove"]
        autoscaling_owned = bool(row.get("autoscaling_owned"))
        terminal = row.get("observed_state") in {"terminated", "absent"} or bool(
            row.get("release_committed_at")
        )
        if not entry:
            reasons.append(
                {"code": "provider_unavailable", "message": "Provider is not configured."}
            )
        # Before the stale observation it leads to: a server's card shows its first reason.
        rejected = row.get("connection_status") == CONNECTION_REJECTED
        if rejected and not terminal:
            reasons.append(dict(CREDENTIAL_REJECTED_REASON))
        stale = _failed_read_reason(row, entry.label if entry else row["provider_id"], now)
        if stale is not None:
            reasons.append(stale)
        rotation: dict[str, Any] | None = row.get("rotation") or None
        if not terminal and caps:
            self._lifecycle_actions(
                row, caps, actions, reasons, autoscaling_owned=autoscaling_owned
            )
            if (
                rotation is not None
                and rotation_needs_source(rotation, row)
                and not rotation_stuck(rotation)
            ):
                # The store refuses it until the move is cancelled or finished.
                actions = [action for action in actions if action != "retire"]
        hosts = row.get("hosts") or []
        policy = RenewalPolicy.model_validate(row.get("policy") or {})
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
            and row.get("desired_state", "present") == "present"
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
            registers = configuration.get("host_key_source") == "registration"
            ssh_host_key_policy = "registration" if registers else "known_hosts"
        return {
            "id": row["id"],
            "name": row["name"],
            "provider_id": row["provider_id"],
            # IDs only: secrets and the rest of the configuration stay private.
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
            **_extendable_from(row, caps),
            "observed_at": row.get("observed_at"),
            "check_interval_seconds": (
                (
                    rejected_recheck_seconds(
                        row.get("expires_at") if row.get("expiration_known") else None,
                        datetime.now(UTC),
                    )
                    if rejected
                    else self.observation_seconds()
                )
                if not terminal and row.get("external_id") and entry and self.secrets.configured
                else None
            ),
            "policy": policy.model_dump(),
            "created_at": row.get("created_at"),
            "predecessor_id": row.get("predecessor_id"),
            "rotation": self._rotation_view(
                row, policy, rotation, autoscaling_owned=autoscaling_owned
            ),
            "creation": _creation_view(row, terminal=terminal),
            "revision": row["revision"],
            "policy_revision": row.get("policy_revision", 0),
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

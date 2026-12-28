"""Move a Host to a replacement node before its cloud lease ends.

The whole Host moves: its name, its sandbox namespace and its Docker and
containerd state. A replacement node is allocated, registers its host key,
installs the recipe and copies the Host's state while the old node still
serves. Claims then pause, the old node stops, the last changes are copied,
the Host name is handed over and the Host starts on the new node with a fresh
enrollment. Until the new node is verified, every failure rolls back to the old
node, whose state is never touched before that point. Once the old server has
ended there is nothing to roll back to: a replacement with the final copy stays,
and one with an earlier copy is kept until an administrator decides.

The replacement's acquisition and copy run as its own ``acquire`` operation. The
old allocation's ``rotate`` operation orchestrates the rest, and a ``discard``
operation releases a replacement that failed.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import SecretStr

from cloud_agent.application.compute_archive_room import archives_fit
from cloud_agent.application.compute_clock import moment as _moment, now as _now
from cloud_agent.application.compute_creation_progress import UNLISTED_SINCE
from cloud_agent.application.compute_release import (
    NEVER_CREATED,
    recorded_evidence,
    release_evidence,
)
from cloud_agent.application.compute_rotation_ended import ENDED, EndedSource, has_left
from cloud_agent.application.compute_setup import load_control_plane_host_release
from cloud_agent.application.host_commands import HostCommands
from cloud_agent.domain.compute import (
    ComputeRefusal,
    bootstrap_reasons,
    discard_request_id,
    fingerprint,
    refused_for_capacity,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import NodeObservation, ProviderError
from cloud_agent.ports.external.host_bootstrap import (
    STOP_ALLOWANCE_SECONDS,
    BootstrapIntent,
    DeploymentProfile,
    default_namespace,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host
from cloud_agent.schemas.compute import RenewalPolicy, RetireComputeRequest
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.application.compute_reconcile import ComputeReconciler
    from cloud_agent.application.compute_setup import HostRelease

logger = get_logger(__name__)

# A replacement that is not ready to take over within this time is abandoned.
_CANDIDATE_TIMEOUT = timedelta(hours=2)
# A pre-copy older than this is refreshed once claims pause, to keep the pause short.
_PRECOPY_FRESHNESS = timedelta(minutes=15)
# Expected duration of stop, final copy, handover and start, plus a margin.
_SWITCH_ALLOWANCE = timedelta(minutes=10)
_DRAIN_MARGIN = timedelta(minutes=30)
# Alert urgently if turns still run this close to expiry; an active turn is never killed.
_LATE_DRAIN = timedelta(minutes=20)
_VERIFY_TIMEOUT = timedelta(minutes=10)
# How long the original node is restarted over a connection that fails. The first try may have to
# wait there for the end of a stop.
_RESTART_TIMEOUT = _VERIFY_TIMEOUT + timedelta(seconds=STOP_ALLOWANCE_SECONDS)
# SSH failures that say nothing about the node's state: a restart is retried.
_TRANSIENT_SSH = {"result_unknown", "ssh_connection_failed"}
_CLOCK_TOLERANCE = timedelta(seconds=2)
_FINAL_REMINDER = timedelta(hours=1)
_SYSTEMIC_REPEATS = 3
_DEFAULT_TURN_LIMIT = timedelta(seconds=HOST_SETTINGS_BY_KEY["agent_timeout_s"].default)
_ACTIVE = {"pending", "running", "waiting", "blocked", "unknown"}

_CREDENTIAL_CODES = {
    "credential_invalid",
    "credential_unavailable",
    "permission_denied",
    "secret_store_unavailable",
}
_CONFIGURATION_CODES = {
    "deployment_profile_invalid",
    "invalid_configuration",
    "registration_unavailable",
    "request_rejected",
    "unsupported_capability",
    "unsupported_node_count",
}
# Failures no other node type can fix: stop at the first one.
_STOPPING_CLASSES = {"configuration", "credentials"}


def classify_candidate_failure(
    operation: dict[str, Any], candidate: dict[str, Any]
) -> tuple[str, str]:
    """Sort a failed replacement by what can be seen: (failure class, code)."""
    reasons = (operation.get("result") or {}).get("blocked_reasons") or []
    code = str(reasons[0].get("code")) if reasons else str(operation.get("state") or "missing")
    if code in _CREDENTIAL_CODES:
        return "credentials", code
    if code in _CONFIGURATION_CODES:
        return "configuration", code
    if code in {"resource_failed", "capacity_unavailable"} and not candidate.get("nodes"):
        return "no_capacity", code
    return "setup_failed", code


def next_node_type(
    policy: RenewalPolicy, attempts: list[dict[str, Any]]
) -> tuple[str | None, str | None]:
    """Return the next node type to try, or the reason no further type is tried."""
    for attempt in attempts:
        if attempt["class"] in _STOPPING_CLASSES:
            return None, attempt["class"]
    recent = attempts[-_SYSTEMIC_REPEATS:]
    if len(recent) == _SYSTEMIC_REPEATS and len({a["class"] for a in recent}) == 1:
        return None, "systemic_" + recent[0]["class"]
    tried = {attempt["node_type"] for attempt in attempts}
    for node_type in policy.node_types:
        if node_type not in tried:
            return node_type, None
    return None, "candidates_exhausted"


#: What identifies a server's own resources, which a replacement must never reuse.
_OWN_RESOURCE_KEYS = frozenset(
    {
        "external_id",
        "name",
        "server_id",
        "host_reservation_id",
        "floatingip_reservation_id",
        "public_network_id",
        "floating_ip",
        "floating_ip_marker",
        "image_id",
        "flavor_id",
        "network_id",
        "project_id",
    }
)


def candidate_configuration(
    source: dict[str, Any], policy: RenewalPolicy, node_type: str, provider_id: str = "cloudlab"
) -> dict[str, Any]:
    """Derive a replacement's provider request from the node it replaces."""
    configuration = {key: value for key, value in source.items() if key not in _OWN_RESOURCE_KEYS}
    if provider_id == "chameleon":
        configuration["node_type"] = node_type
        return configuration
    configuration["bindings"] = {
        **(source.get("bindings") or {}),
        policy.node_type_binding: node_type,
    }
    return configuration


async def load_host_release_for_allocations(
    allocations: list[dict[str, Any]],
    loader: Callable[[], HostRelease | None] = load_control_plane_host_release,
) -> HostRelease | None:
    """Load the bundle off-loop when a live allocation may need its protection."""
    if not any(
        not allocation.get("release_committed_at")
        and allocation.get("observed_state") not in {"terminated", "absent"}
        for allocation in allocations
    ):
        return None
    return await asyncio.to_thread(loader)


def newest_upgrade(operations: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A server's newest rollout; its operations come newest first."""
    return next((op for op in operations if op.get("kind") == "upgrade"), None)


def host_release_blocks_rotation(
    operations: list[dict[str, Any]], release: HostRelease | None
) -> bool:
    """Whether an unfinished upgrade for this release must hold rotation."""
    upgrade = newest_upgrade(operations)
    if release is None or upgrade is None:
        return False
    unfinished = upgrade.get("state") not in {"succeeded", "cancelled"}
    return unfinished and (upgrade.get("parameters") or {}).get("deployment_sha") == release.sha


class ComputeRotation:
    """The rotate and discard workflows, executed by the compute reconciler."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps
        self.repository = reconciler.repository
        self.host_pool = reconciler.host_pool
        self.bootstrap = reconciler.bootstrap
        self.commands = reconciler.commands
        self.ended_source = EndedSource(self)
        self._reminded: set[str] = set()

    # ---- scheduling ------------------------------------------------------

    @staticmethod
    def replaces_renewal(row: dict[str, Any], policy: RenewalPolicy, now: datetime) -> bool:
        """Whether a node is replaced instead of extended: it reached its maximum age."""
        created = _moment(row.get("created_at"))
        return (
            policy.rotation_enabled
            and not row.get("autoscaling_owned")
            and created is not None
            and (now - created).total_seconds() >= policy.max_node_age_seconds
        )

    def due(
        self,
        row: dict[str, Any],
        policy: RenewalPolicy,
        operations: list[dict[str, Any]],
        now: datetime,
        expires: datetime,
    ) -> str | None:
        """Return why this allocation's Host must move now, if it must.

        A server being released is not replaced, however its renewal ends.
        """
        if (
            not policy.rotation_enabled
            or row.get("desired_state") != "present"
            or row.get("autoscaling_owned")
            or row.get("mode") != "provision"
            or row.get("management_mode") != "manage"
            or len(row.get("hosts") or []) != 1
            or len(row.get("nodes") or []) != 1
            or any(op["kind"] == "rotate" and op["state"] != "cancelled" for op in operations)
        ):
            return None
        if self.replaces_renewal(row, policy, now):
            return "max_age"
        prefix = f"renew:{row['id']}:{int(expires.timestamp())}:"
        renewals = [op for op in operations if str(op.get("request_id", "")).startswith(prefix)]
        if any(op["state"] in {"blocked", "failed", "cancelled"} for op in renewals):
            return "renewal_refused"
        unconfirmed = renewals and all(op["state"] != "succeeded" for op in renewals)
        if unconfirmed and expires - now <= timedelta(seconds=policy.renew_before_seconds / 2):
            return "renewal_unconfirmed"
        return None

    async def start(self, row: dict[str, Any], trigger: str, expires: datetime) -> bool:
        """Queue one automatic move for this lease; duplicates are refused by the store."""
        parameters = {"allocation_id": row["id"], "trigger": trigger}
        try:
            operation = await self.repository.create_operation(
                request_id=f"rotate:{row['id']}:{int(expires.timestamp())}",
                fingerprint=fingerprint("rotate", parameters),
                kind="rotate",
                allocation_id=row["id"],
                parameters=parameters,
                requested_by="compute-rotation",
            )
        except ValueError as exc:
            logger.info(
                "compute_rotation_not_started",
                extra={"allocation_id": row["id"], "reason": str(exc)},
            )
            return (
                isinstance(exc, StorageConflict) and exc.code is ConflictCode.ROTATION_IN_PROGRESS
            )
        if operation.get("state") in {"succeeded", "failed", "cancelled"}:
            # The store returned this lease's earlier, finished move.
            return False
        logger.warning(
            "compute_rotation_started", extra={"allocation_id": row["id"], "trigger": trigger}
        )
        return True

    async def replaces_in_time(
        self, operations: list[dict[str, Any]], now: datetime, expires: datetime
    ) -> bool:
        """Whether a move underway replaces this node without the lease being extended.

        Only until the drain deadline: a late or stopped move needs the old node.
        """
        for operation in operations:
            if operation["kind"] != "rotate" or operation["state"] == "cancelled":
                continue
            result = operation.get("result") or {}
            if operation["state"] == "succeeded" or result.get("verified"):
                return True
            if operation["state"] not in {"pending", "running", "waiting"}:
                return False
            slot = result.get("slot")
            return not slot or now < await self._drain_deadline(slot["host"], expires)
        return False

    async def remind(
        self,
        row: dict[str, Any],
        operations: list[dict[str, Any]],
        now: datetime,
        expires: datetime,
    ) -> None:
        """Alert once more when a move is still unfinished an hour before expiry."""
        if expires - now > _FINAL_REMINDER:
            return
        for operation in operations:
            if (
                operation["kind"] == "rotate"
                and operation["state"] in _ACTIVE
                and operation["id"] not in self._reminded
            ):
                self._reminded.add(operation["id"])
                await self.steps.notify(
                    "compute_rotation_unfinished",
                    row,
                    str(operation.get("step") or operation["state"]),
                )

    # ---- the rotate operation -------------------------------------------

    async def rotate(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Resume the move of this allocation's Host from its last checkpoint.

        Unexpected failures are handled here: the generic operation handler neither
        resumes claims on an untouched Host nor alerts when the Host is already down.
        """
        if allocation.get("autoscaling_owned"):
            await self._block(
                operation,
                None,
                "autoscaling_managed",
                "Autoscaling does not support node replacement.",
            )
            return
        try:
            await self._resume(operation, allocation)
        except Exception as exc:
            if isinstance(exc, StorageConflict) and exc.code is ConflictCode.OPERATION_LEASE_LOST:
                raise
            await self.stop_for_attention(operation, exc)

    async def stop_for_attention(self, operation: dict[str, Any], exc: Exception) -> None:
        """Block after an unexpected failure and alert.

        Claims resume when the original node was not stopped, and stay paused when it
        was. A move already verified on its new node keeps serving there instead.
        """
        result = operation.get("result") or {}
        slot = result.get("slot")
        # Our own codes only: any other error text may carry remote or stored data.
        if isinstance(exc, ProviderError | ComputeRefusal):
            code = exc.code
        elif isinstance(exc, ComputeSecretError):
            code = "credential_unavailable"
        elif isinstance(exc, ValueError):
            code = "resource_state_conflict"
        else:
            code = "internal_error"
            logger.error(
                "compute_rotation_interrupted",
                extra={"operation_id": operation["id"], "error_type": type(exc).__name__},
            )
        if result.get("verified") and slot:
            await self._defer_cleanup(operation, slot["host"], code)
            return
        if result.get("source_stopping") or result.get("source_stopped") or result.get("rebound"):
            await self._block(
                operation,
                slot,
                code,
                "The move failed while the Host was stopped. Claims stay paused; "
                "retry the move to resume it from its last step.",
                critical=True,
            )
            return
        await self._block(
            operation, slot, code, "The move could not continue. Check it, then retry it."
        )

    async def _resume(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        result = operation.setdefault("result", {})
        if result.get("rollback"):
            await self._roll_back(operation, allocation)
            return
        if result.get("verified"):
            await self._clean_up(operation, allocation)
            return
        if result.get("rebound"):
            await self._take_over(operation, allocation)
            return
        if allocation.get("observed_state") in ENDED and not result.get("final_copied"):
            await self.ended_source.settle(operation)
            return
        if await self.ended_source.host_removed(operation, allocation):
            return
        slot = result.get("slot") or await self._begin(operation, allocation)
        if slot is None:
            return
        if not result.get("source_stopped"):
            await self.ended_source.forget_last_copy(operation, slot)
            # Drain by the deadline even while the replacement is still being acquired.
            expires = _moment(allocation.get("expires_at"))
            if (
                not operation["result"].get("hold_set")
                and expires is not None
                and _now() >= await self._drain_deadline(slot["host"], expires)
            ):
                await self._pause_claims(operation, allocation, slot)
            candidate = await self._prepared_candidate(operation, allocation, slot)
            if (
                candidate is None
                or not await self._drained(operation, allocation, slot)
                or not await archives_fit(self, operation, allocation, slot, candidate)
            ):
                return
            try:
                await self._refresh_copy(operation, allocation, slot, candidate)
                if await self.ended_source.host_removed(operation, allocation):
                    return
                # The stop may take effect even when SSH reports a failure.
                await self.steps.checkpoint(operation, "stopping_source", {"source_stopping": True})
                await self.bootstrap.stop(*self._source(operation, allocation, slot))
            except ProviderError as exc:
                await self._start_rollback(operation, allocation, "switch_failed", exc.code)
                return
            await self.steps.checkpoint(
                operation,
                "copying_final",
                {"source_stopped": True, "stopped_at": _now().isoformat()},
            )
        try:
            await self._hand_over(operation, allocation, slot)
        except ProviderError as exc:
            await self._start_rollback(operation, allocation, "switch_failed", exc.code)
            return
        await self._take_over(operation, allocation)

    async def _begin(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Check this allocation can move and record the Host identity that moves."""
        entry = self.commands.registry.get(allocation["provider_id"])
        caps = entry.provider.capabilities()
        nodes, hosts = allocation.get("nodes") or [], allocation.get("hosts") or []
        if (
            allocation.get("mode") != "provision"
            or allocation.get("management_mode") != "manage"
            or not (caps.can_release and caps.can_extend and "provision" in caps.acquisition_modes)
        ):
            await self._block(operation, None, "rotation_unsupported", "This server cannot move.")
            return None
        if (allocation.get("configuration") or {}).get("host_key_source") != "registration":
            await self._block(
                operation,
                None,
                "rotation_needs_registration",
                "A replacement node can only be trusted when it registers its host keys.",
            )
            return None
        if len(nodes) != 1 or len(hosts) != 1 or hosts[0].get("compute_node_id") != nodes[0]["id"]:
            await self._block(
                operation,
                None,
                "rotation_unsupported",
                "Only a server running exactly one Host can move.",
            )
            return None
        node = nodes[0]
        slot = {
            "host": hosts[0]["host"],
            "namespace": allocation.get("slot_namespace") or default_namespace(node["id"]),
            "node_id": node["id"],
        }
        await self.steps.checkpoint(
            operation,
            "selecting_candidate",
            {"slot": slot, "attempts": [], "started_at": _now().isoformat()},
        )
        return slot

    # ---- the replacement node -------------------------------------------

    async def _prepared_candidate(
        self, operation: dict[str, Any], allocation: dict[str, Any], slot: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Return the replacement once it is staged and copied, or None while waiting."""
        result = operation["result"]
        current = result.get("candidate")
        if current:
            current = await self._with_queued_release(operation, current)
        if current and current.get("discard_id"):
            if not await self._released_candidate(operation, slot, current):
                return None
            current = None
        if not current:
            current = await self._open_candidate(operation, allocation, slot)
            if current is None:
                return None
        failing = operation["result"].get("failing") or {}
        if failing.get("candidate") == current["id"]:
            await self._fail_candidate(operation, slot, current, *failing["failure"])
            return None
        candidate = await self.steps.allocation(current["id"])
        acquire = await self.repository.get_operation(current["operation_id"])
        state = acquire["state"] if acquire else "missing"
        if state == "succeeded" and acquire is not None and acquire.get("step") == "staged":
            if candidate.get("observed_state") == "ready" and not candidate.get(
                "release_committed_at"
            ):
                return candidate
            failure = ("setup_failed", "candidate_lost")
        elif state in {"blocked", "failed", "cancelled", "missing", "succeeded"}:
            failure = classify_candidate_failure(acquire or {}, candidate)
        elif state == "unknown":
            await self._block_unknown_candidate(operation, slot)
            return None
        else:
            unfinished = await self._unfinished_failure(operation, current, acquire, candidate)
            if unfinished is None:
                await self.steps.wait(
                    operation,
                    "preparing_candidate",
                    f"Preparing a replacement node ({current['node_type']}).",
                )
                return None
            failure = unfinished
        await self._fail_candidate(operation, slot, current, *failure)
        return None

    async def _released_candidate(
        self, operation: dict[str, Any], slot: dict[str, Any], current: dict[str, Any]
    ) -> bool:
        """Forget a given-up replacement once it is released; else wait, or block."""
        discard = await self.repository.get_operation(current["discard_id"])
        if discard is None or discard["state"] in {"blocked", "failed", "cancelled", "unknown"}:
            await self._block(
                operation,
                slot,
                "candidate_release_failed",
                "A failed replacement node could not be released. Check its operation.",
            )
            return False
        if discard["state"] != "succeeded":
            await self.steps.wait(
                operation,
                "releasing_candidate",
                "Releasing a replacement node that could not be used.",
            )
            return False
        await self.steps.checkpoint(operation, "selecting_candidate", {"candidate": None})
        return True

    async def _block_unknown_candidate(
        self, operation: dict[str, Any], slot: dict[str, Any] | None
    ) -> None:
        await self._block(
            operation,
            slot,
            "candidate_acquisition_unknown",
            "The replacement node's creation could not be confirmed. "
            "Identify it with the provider before retrying.",
        )

    async def _unfinished_failure(
        self,
        operation: dict[str, Any],
        current: dict[str, Any],
        acquire: dict[str, Any] | None,
        candidate: dict[str, Any],
    ) -> tuple[str, str] | None:
        """Give up a replacement still being acquired, or return None to keep waiting."""
        if (
            acquire is not None
            and refused_for_capacity(acquire, candidate)
            and await self._abandon(operation, current, refused=True) is not None
        ):
            # What the store confirmed, not only what was read before.
            return "no_capacity", "capacity_unavailable"
        if _now() - (_moment(current["created_at"]) or _now()) > _CANDIDATE_TIMEOUT:
            return "setup_failed", "candidate_timeout"
        # A ready server lists its nodes within moments, or perhaps never. It must not use up the
        # time that another replacement needs before the old server's lease ends.
        unlisted = _moment(((acquire or {}).get("result") or {}).get(UNLISTED_SINCE))
        if unlisted is not None:
            source = await self.steps.allocation(operation["allocation_id"])
            expires = _moment(source.get("expires_at"))
            if expires is not None and _now() - unlisted > expires - _now():
                return "setup_failed", "candidate_timeout"
        return None

    @staticmethod
    def _candidate_request(operation: dict[str, Any]) -> str:
        """The request that creates the replacement for the next attempt."""
        attempts = operation["result"].get("attempts") or []
        return f"rotate:{operation['id']}:{len(attempts) + 1}"

    async def _unrecorded_candidate(self, operation: dict[str, Any]) -> dict[str, Any] | None:
        """Record a replacement created just before an earlier run could save it."""
        existing = await self.repository.list_operations(
            request_id=self._candidate_request(operation)
        )
        if not existing:
            return None
        acquire = existing[0]
        candidate = await self.steps.allocation(acquire["allocation_id"])
        current = {
            "id": candidate["id"],
            "operation_id": acquire["id"],
            "node_type": acquire["parameters"]["node_type"],
            "profile": candidate["deployment_profile"]["id"],
            "created_at": candidate["created_at"].isoformat(),
        }
        await self.steps.checkpoint(operation, "preparing_candidate", {"candidate": current})
        return current

    async def _open_candidate(
        self, operation: dict[str, Any], allocation: dict[str, Any], slot: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Allocate the next replacement node type, or block when none should be tried."""
        recovered = await self._unrecorded_candidate(operation)
        if recovered is not None:
            return recovered
        result = operation["result"]
        policy = RenewalPolicy.model_validate(allocation.get("policy") or {})
        attempts = list(result.get("attempts") or [])
        request_id = self._candidate_request(operation)
        node_type, stop = next_node_type(policy, attempts[result.get("attempt_floor", 0) :])
        if node_type is None:
            await self._block(
                operation,
                slot,
                stop or "candidates_exhausted",
                "No replacement node could be prepared: " + (stop or "").replace("_", " ") + ".",
            )
            return None
        profile = await self._free_profile(exclude=(allocation.get("deployment_profile") or {}))
        if profile is None:
            await self._block(
                operation,
                slot,
                "deployment_profile_unavailable",
                "Configure a spare deployment profile for the replacement node.",
            )
            return None
        entry = self.commands.registry.get(allocation["provider_id"])
        configuration = entry.provider.validate_config(
            "provision",
            candidate_configuration(
                allocation["configuration"], policy, node_type, allocation["provider_id"]
            ),
        )
        parameters = {
            "rotation_operation_id": operation["id"],
            "source_allocation_id": allocation["id"],
            "node_type": node_type,
        }
        try:
            acquire = await self.repository.create_rotation_candidate(
                source_allocation_id=allocation["id"],
                allocation={
                    "name": f"{allocation['name']} ({node_type})"[:120],
                    "provider_id": allocation["provider_id"],
                    "connection_id": allocation.get("connection_id"),
                    "ssh_connection_id": allocation.get("ssh_connection_id"),
                    "configuration": configuration,
                    "deployment_profile": profile.model_dump(mode="json"),
                    "policy": allocation.get("policy") or {},
                    "lease_managed": allocation.get("lease_managed", False),
                    "release_supported": allocation.get("release_supported", False),
                    "slot_host": slot["host"],
                    "slot_namespace": slot["namespace"],
                },
                request_id=request_id,
                fingerprint=fingerprint("acquire", parameters),
                parameters=parameters,
                **self.steps.fence(operation),
            )
        except StorageConflict as exc:
            if exc.code is not ConflictCode.DEPLOYMENT_PROFILE_IN_USE:
                raise
            await self.steps.wait(
                operation, "selecting_candidate", "Waiting for a free deployment profile."
            )
            return None
        current = {
            "id": acquire["allocation_id"],
            "operation_id": acquire["id"],
            "node_type": node_type,
            "profile": profile.id,
            "created_at": _now().isoformat(),
        }
        await self.steps.checkpoint(operation, "preparing_candidate", {"candidate": current})
        return current

    async def _free_profile(self, *, exclude: dict[str, Any]) -> DeploymentProfile | None:
        """Pick a deployment profile no live allocation holds; the store rechecks it."""
        occupied = {
            (row.get("deployment_profile") or {}).get("id")
            for row in await self.repository.list_allocations()
            if row.get("observed_state") not in {"terminated", "absent"}
        }
        for profile in (await self.commands.deployment_profiles()).values():
            if (
                profile.id not in occupied
                and profile.id != exclude.get("id")
                and profile.deployment_sha == exclude.get("deployment_sha")
                and profile.source_sha256 == exclude.get("source_sha256")
            ):
                if exclude.get("sandbox_storage_path") is not None:
                    # Storage belongs to the Host and survives a change of profile.
                    return profile.model_copy(
                        update={"sandbox_storage_path": exclude["sandbox_storage_path"]}
                    )
                return profile
        return None

    async def _fail_candidate(
        self,
        operation: dict[str, Any],
        slot: dict[str, Any],
        current: dict[str, Any],
        failure_class: str,
        code: str,
        *,
        restarted: bool = False,
    ) -> None:
        """Record one failed node type and queue the release of its node."""
        if await self.ended_source.keeps_last_copy(
            operation, slot, current, (failure_class, code), restarted=restarted
        ):
            return
        result = operation["result"]
        attempts = list(result.get("attempts") or [])
        if not any(attempt.get("candidate") == current["id"] for attempt in attempts):
            attempts.append(
                {
                    "candidate": current["id"],
                    "node_type": current["node_type"],
                    "class": failure_class,
                    "code": code,
                    "at": _now().isoformat(),
                }
            )
            await self.steps.checkpoint(operation, "releasing_candidate", {"attempts": attempts})
            await self.steps.alert(
                operation, "compute_rotation_attempt_failed", host=slot["host"], reason=code
            )
        discard = await self._abandon(operation, current)
        if discard is not None:
            await self.steps.checkpoint(
                operation,
                "releasing_candidate",
                {"candidate": {**current, "discard_id": discard["id"]}},
            )
        await self.steps.wait(
            operation, "releasing_candidate", "Releasing a replacement node that could not be used."
        )

    async def _abandon(
        self, operation: dict[str, Any], current: dict[str, Any], *, refused: bool = False
    ) -> dict[str, Any] | None:
        """Stop a candidate's work and queue its one release; None while it cannot stop."""
        parameters = {"allocation_id": current["id"]}
        return await self.repository.abandon_candidate(
            allocation_id=current["id"],
            request_id=discard_request_id(current["id"]),
            fingerprint=fingerprint("discard", parameters),
            refused_acquisition_id=current["operation_id"] if refused else None,
            **self.steps.fence(operation),
        )

    async def _queued_release(self, current: dict[str, Any]) -> dict[str, Any] | None:
        """The operation that releases a given-up replacement, if one is queued."""
        queued = await self.repository.list_operations(request_id=discard_request_id(current["id"]))
        return queued[0] if queued else None

    async def _with_queued_release(
        self, operation: dict[str, Any], current: dict[str, Any]
    ) -> dict[str, Any]:
        """The replacement, with a release that was queued just before a run could record it.

        That release goes on, so the replacement neither takes over nor is kept.
        """
        if current.get("discard_id"):
            return current
        queued = await self._queued_release(current)
        if queued is None:
            return current
        current = {**current, "discard_id": queued["id"]}
        await self.steps.checkpoint(operation, "releasing_candidate", {"candidate": current})
        return current

    async def stage_candidate(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
    ) -> None:
        """Install the recipe on a replacement node and copy its predecessor's state."""
        result = operation.setdefault("result", {})
        if not result.get("staged"):
            await self.steps.checkpoint(operation, "staging")
            staged = await self.bootstrap.stage(node, profile, intent)
            if not staged.ready:
                await self.reconciler.bootstrap_blocked(operation, staged.blocked_reasons)
                return
            await self.steps.checkpoint(operation, "copying", {"staged": True})
        source = await self.steps.allocation(allocation["predecessor_id"])
        if source.get("observed_state") in ENDED:
            raise ProviderError("source_ended", "The server this node copies from has ended")
        first = not result.get("copy_started")
        if first:
            await self.steps.checkpoint(operation, "copying", {"copy_started": True})
        copied = await self.bootstrap.transfer(
            self.reconciler.node_observation(source["nodes"][0]),
            node,
            profile,
            intent,
            final=False,
            first=first,
        )
        await self.steps.finish(
            operation,
            "succeeded",
            "staged",
            "The replacement node is ready to take the Host over.",
            result={
                "precopied_at": _now().isoformat(),
                "precopy_bytes": copied.bytes_transferred,
                "precopy_seconds": copied.seconds,
                "precopy_streams": copied.streams,
                "external_pending": False,
            },
        )

    # ---- pausing and switching ------------------------------------------

    async def _turn_limit(self, host: str) -> timedelta:
        row = await self.host_pool.get_host(host=host) or {}
        for settings in (row.get("settings_applied"), row.get("settings_desired")):
            value = settings.get("agent_timeout_s") if isinstance(settings, dict) else None
            if isinstance(value, int | float) and value > 0:
                return timedelta(seconds=float(value))
        return _DEFAULT_TURN_LIMIT

    async def _drained(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        slot: dict[str, Any],
    ) -> bool:
        """Pause claims at a quiet moment, or at the deadline, and wait for running turns."""
        result = operation["result"]
        host = slot["host"]
        now = _now()
        expires = _moment(allocation.get("expires_at"))
        deadline = await self._drain_deadline(host, expires) if expires is not None else now
        running = await self.repository.running_attempts(host=host)
        if not result.get("hold_set"):
            if running and now < deadline:
                await self.steps.wait(
                    operation,
                    "waiting_for_idle",
                    f"Waiting for a moment with no running turn (until {deadline:%H:%M} UTC).",
                    retry=15,
                )
                return False
            await self._pause_claims(operation, allocation, slot)
            running = await self.repository.running_attempts(host=host)
        if running:
            if expires is not None and expires - now <= _LATE_DRAIN:
                await self.steps.alert(
                    operation,
                    "compute_rotation_drain_overdue",
                    host=host,
                    reason=f"{running}_running",
                )
            await self.steps.wait(
                operation,
                "draining",
                f"New work is paused; waiting for {running} running "
                f"{'turn' if running == 1 else 'turns'} to finish.",
                retry=15,
            )
            return False
        return True

    async def _drain_deadline(self, host: str, expires: datetime) -> datetime:
        """Leave time for one whole running turn, the switch and a safety margin."""
        return expires - await self._turn_limit(host) - _SWITCH_ALLOWANCE - _DRAIN_MARGIN

    async def _pause_claims(
        self, operation: dict[str, Any], allocation: dict[str, Any], slot: dict[str, Any]
    ) -> None:
        """Pause new work even when a replacement is not ready by the drain deadline."""
        now = _now()
        expires = _moment(allocation.get("expires_at"))
        started = _moment(operation["result"].get("started_at")) or now
        if expires is not None and await self._drain_deadline(slot["host"], expires) <= started:
            await self.steps.alert(
                operation,
                "compute_rotation_lead_time_short",
                host=slot["host"],
                reason="forced_drain",
            )
        await self.repository.set_rotation_hold(
            host=slot["host"],
            allocation_id=allocation["id"],
            source_id=operation["id"],
            scope="all_claims",
            **self.steps.fence(operation),
        )
        await self.steps.checkpoint(
            operation, "draining", {"hold_set": True, "hold_set_at": now.isoformat()}
        )

    async def _refresh_copy(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        slot: dict[str, Any],
        candidate: dict[str, Any],
    ) -> None:
        """Copy again while paused if the staged copy is old, to keep the stop short."""
        result = operation["result"]
        acquire = await self.repository.get_operation(result["candidate"]["operation_id"]) or {}
        copied_at = _moment(
            result.get("refreshed_at") or (acquire.get("result") or {}).get("precopied_at")
        )
        if copied_at is not None and _now() - copied_at <= _PRECOPY_FRESHNESS:
            return
        await self.steps.checkpoint(operation, "refreshing_copy")
        source, _, _ = self._source(operation, allocation, slot)
        target, profile, intent = self._target(operation, candidate)
        await self.bootstrap.transfer(source, target, profile, intent, final=False)
        await self.steps.checkpoint(
            operation, "refreshing_copy", {"refreshed_at": _now().isoformat()}
        )

    async def _hand_over(
        self, operation: dict[str, Any], allocation: dict[str, Any], slot: dict[str, Any]
    ) -> None:
        """Copy the stopped Host's last changes and give its name to the replacement."""
        result = operation["result"]
        candidate = await self.steps.allocation(result["candidate"]["id"])
        target, profile, intent = self._target(operation, candidate)
        if not result.get("final_copied"):
            source, _, _ = self._source(operation, allocation, slot)
            copied = await self.bootstrap.transfer(source, target, profile, intent, final=True)
            await self.steps.checkpoint(
                operation,
                "handing_over",
                {
                    "final_copied": True,
                    "final_copy_seconds": copied.seconds,
                    "final_copy_bytes": copied.bytes_transferred,
                },
            )
        await self.repository.rebind_slot_host(
            host=slot["host"],
            from_node_id=slot["node_id"],
            to_node_id=candidate["nodes"][0]["id"],
            **self.steps.fence(operation),
        )
        await self.steps.checkpoint(operation, "starting_target", {"rebound": True})

    async def _take_over(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Start the Host on the replacement node and resume claims once it is verified."""
        result = operation["result"]
        slot = result["slot"]
        candidate = await self.steps.allocation(result["candidate"]["id"])
        target, profile, intent = self._target(operation, candidate)
        if result.get("target_started") and await self.ended_source.credential_revoked(slot):
            again = {"target_started": False, "reenroll_target": True}
            await self.steps.checkpoint(operation, "starting_target", again)
            result = operation["result"]
        if not result.get("target_started"):
            token, _ = await HostCommands(self.host_pool).enroll_token(
                host=slot["host"],
                ttl_seconds=profile.deploy_seconds + 300,
                actor="compute-rotation",
            )
            issued = _now()
            await self.steps.checkpoint(
                operation, "starting_target", {"token_issued_at": issued.isoformat()}
            )
            try:
                deployed = await self.bootstrap.deploy(
                    target,
                    profile,
                    intent,
                    SecretStr(token),
                    prerequisites=False,
                    reenroll=bool(result.get("reenroll_target")),
                )
            except ProviderError as exc:
                await self._start_rollback(operation, allocation, "takeover_failed", exc.code)
                return
            if not deployed.ready:
                code = deployed.blocked_reasons[0] if deployed.blocked_reasons else "not_ready"
                await self._start_rollback(operation, allocation, "takeover_failed", code)
                return
            await self.steps.checkpoint(
                operation,
                "verifying_target",
                {"target_started": True, "target_started_at": _now().isoformat()},
            )
        # Read again: a checkpoint replaces the result, and an earlier takeover left its times.
        result = operation["result"]
        issued = _moment(result.get("token_issued_at")) or _now()
        started = _moment(result.get("target_started_at")) or issued
        if not await self._serving(slot["host"], target, profile, intent, since=issued):
            if _now() - started > _VERIFY_TIMEOUT:
                await self._start_rollback(operation, allocation, "takeover_failed", "not_verified")
                return
            await self.steps.wait(
                operation,
                "verifying_target",
                "Waiting for the moved Host to come online.",
                retry=15,
            )
            return
        # Point of no return, saved before claims resume: the new node may then write state.
        await self.steps.checkpoint(
            operation, "cleaning_up", {"verified": True, "verified_at": _now().isoformat()}
        )
        await self._clean_up(operation, allocation)

    async def _serving(
        self,
        host: str,
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        *,
        since: datetime,
    ) -> bool:
        """Whether this node runs the Host: ready, enrolled since ``since``, sandbox manager reachable."""
        try:
            readiness = await self.bootstrap.readiness(node, profile, intent)
        except ProviderError:
            return False
        row = await self.host_pool.get_host(host=host)
        heartbeat = _moment((row or {}).get("last_heartbeat_at"))
        if (
            not readiness.ready
            or row is None
            or row.get("status") not in ("online", "draining")
            or not row.get("enrolled")
            or heartbeat is None
            # The heartbeat carries the database's clock, ``since`` this process's.
            or heartbeat < since - _CLOCK_TOLERANCE
        ):
            return False
        sandbox_manager = sandbox_manager_for_host(row)
        if sandbox_manager is None:
            return False
        try:
            await sandbox_manager.health()
        except SandboxManagerError:
            return False
        return True

    async def _clean_up(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Remove the transfer key and the old copy, then release the old node."""
        result = operation["result"]
        slot = result["slot"]
        candidate = await self.steps.allocation(result["candidate"]["id"])
        await self.repository.set_rotation_hold(
            host=slot["host"],
            allocation_id=candidate["id"],
            source_id=operation["id"],
            scope=None,
            **self.steps.fence(operation),
        )
        source, _, _ = self._source(operation, allocation, slot)
        target, _, _ = self._target(operation, candidate)
        if not result.get("transfer_revoked"):
            try:
                await self.bootstrap.revoke_transfer(
                    None if has_left(allocation) else source,
                    None if has_left(candidate) else target,
                )
            except ProviderError as exc:
                await self._defer_cleanup(operation, slot["host"], exc.code)
                return
            await self.steps.checkpoint(operation, "cleaning_up", {"transfer_revoked": True})
        if not result.get("retire_requested") and not has_left(allocation):
            lost = candidate.get("observed_state") in ENDED
            if (
                lost
                and not candidate.get("release_committed_at")
                and not result.get("source_wiped")
            ):
                await self.ended_source.keep_old_copy(operation, slot, candidate)
                return
            if not await self._release_source(operation, allocation, slot):
                return
        ended = allocation.get("observed_state") in ENDED
        await self.steps.finish(
            operation,
            "succeeded",
            "rotated",
            f"The Host moved to {candidate['name']}. The old server "
            f"{'has ended' if ended else 'is being released'}.",
            result={"blocked_reasons": [], "external_pending": False},
        )
        logger.warning(
            "compute_rotation_completed",
            extra={"operation_id": operation["id"], "host": slot["host"]},
        )

    async def _release_source(
        self, operation: dict[str, Any], allocation: dict[str, Any], slot: dict[str, Any]
    ) -> bool:
        """Delete the old copy and queue the old server's release; False when put off."""
        result = operation["result"]
        source, profile, intent = self._source(operation, allocation, slot)
        try:
            if not result.get("source_wiped"):
                # The deletion may take effect even when this run cannot save that it ended.
                await self.steps.checkpoint(operation, "cleaning_up", {"wipe_started": True})
                await self.bootstrap.wipe(source, profile, intent)
                await self.steps.checkpoint(operation, "cleaning_up", {"source_wiped": True})
            current = await self.steps.allocation(allocation["id"])
            request_id = f"retire:{operation['id']}"
            existing = await self.repository.list_operations(request_id=request_id)
            # Retirement may be stored without our checkpoint: replay its revision.
            revision = (
                existing[0]["parameters"]["expected_revision"] if existing else current["revision"]
            )
            await self.commands.retire(
                allocation["id"],
                RetireComputeRequest(request_id=request_id, expected_revision=revision),
                actor="compute-rotation",
            )
            await self.steps.checkpoint(operation, "cleaning_up", {"retire_requested": True})
        except (ProviderError, ComputeRefusal, ValueError) as exc:
            if isinstance(exc, StorageConflict) and exc.code is ConflictCode.OPERATION_LEASE_LOST:
                raise
            code = getattr(exc, "code", None) or str(exc)
            await self._defer_cleanup(operation, slot["host"], code)
            return False
        return True

    async def _defer_cleanup(self, operation: dict[str, Any], host: str, code: str) -> None:
        """Keep serving on the new node while cleanup retries from its checkpoint."""
        await self.steps.alert(operation, "compute_rotation_cleanup_failed", host=host, reason=code)
        reasons = bootstrap_reasons([code]) or [{"code": code, "message": "Cleanup needs a retry."}]
        await self.steps.wait(
            operation,
            "cleaning_up",
            "The Host is serving on its new node; retrying cleanup of the old node.",
            result={"blocked_reasons": reasons},
        )

    # ---- rolling back ----------------------------------------------------

    async def _start_rollback(
        self, operation: dict[str, Any], allocation: dict[str, Any], failure_class: str, code: str
    ) -> None:
        await self.steps.checkpoint(
            operation,
            "rolling_back",
            {"rollback": {"class": failure_class, "code": code, "at": _now().isoformat()}},
        )
        await self.steps.alert(
            operation,
            "compute_rotation_attempt_failed",
            host=operation["result"]["slot"]["host"],
            reason=code,
        )
        await self._roll_back(operation, allocation)

    async def _roll_back(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Return the Host to its original node, unless that server has ended."""
        current = await self.steps.allocation(allocation["id"])
        if current.get("observed_state") in ENDED:
            await self.ended_source.settle(operation)
            return
        await self._restore_source(operation, allocation)

    async def _source_is_back(self, operation: dict[str, Any], allocation: dict[str, Any]) -> bool:
        """Whether the Host serves after its restart on the original node; else wait, or block."""
        slot, rollback = operation["result"]["slot"], operation["result"]["rollback"]
        restarted = _moment(rollback["restarted_at"]) or _now()
        source = self._source(operation, allocation, slot)
        if await self._serving(slot["host"], *source, since=restarted):
            return True
        waiting_since = _moment(rollback.get("restart_completed_at")) or restarted
        if _now() - waiting_since <= _VERIFY_TIMEOUT:
            await self.steps.wait(
                operation,
                "rolling_back",
                "Waiting for the Host to come back on its original node.",
                retry=15,
            )
            return False
        # A retry restarts the Host and waits for it anew.
        again = {**rollback, "restart_completed": False, "restart_since": None}
        await self.steps.checkpoint(operation, "rolling_back", {"rollback": again})
        await self._block(
            operation,
            slot,
            "rotation_rollback_failed",
            "The Host did not come back online on its original node.",
            critical=True,
        )
        return False

    async def _restore_source(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Start the Host on its original node again, whose state was never changed."""
        result = operation["result"]
        rollback = dict(result["rollback"])
        slot = result["slot"]
        candidate = await self.steps.allocation(result["candidate"]["id"])
        source, source_profile, source_intent = self._source(operation, allocation, slot)
        if result.get("rebound"):
            # The replacement may have enrolled: the original node needs a new credential.
            target, profile, intent = self._target(operation, candidate)
            try:
                await self.bootstrap.stop(target, profile, intent)
            except ProviderError:
                await self._block(
                    operation,
                    slot,
                    "rotation_rollback_target_running",
                    "The replacement node could not be stopped. Claims remain paused until "
                    "it is stopped, so two copies of the Host cannot run together.",
                    critical=True,
                )
                return
            await self.repository.rebind_slot_host(
                host=slot["host"],
                from_node_id=candidate["nodes"][0]["id"],
                to_node_id=slot["node_id"],
                **self.steps.fence(operation),
            )
            rollback["reenroll"] = True
            await self.steps.checkpoint(
                operation, "rolling_back", {"rebound": False, "rollback": rollback}
            )
        if result.get("source_stopping") or result.get("source_stopped"):
            if await self.ended_source.credential_revoked(slot):
                rollback.update(reenroll=True, restart_completed=False)
            if not rollback.get("restart_completed"):
                token: SecretStr | None = None
                if rollback.get("reenroll"):
                    issued, _ = await HostCommands(self.host_pool).enroll_token(
                        host=slot["host"],
                        ttl_seconds=source_profile.deploy_seconds + 300,
                        actor="compute-rotation",
                    )
                    token = SecretStr(issued)
                rollback["restarted_at"] = _now().isoformat()
                rollback["restart_since"] = (
                    rollback.get("restart_since") or rollback["restarted_at"]
                )
                await self.steps.checkpoint(operation, "rolling_back", {"rollback": rollback})
                deployed = None
                try:
                    deployed = await self.bootstrap.deploy(
                        source,
                        source_profile,
                        source_intent,
                        token,
                        prerequisites=False,
                        reenroll=token is not None,
                    )
                except ProviderError as exc:
                    # The Host is down on both nodes. A lost connection is retried for
                    # a while (the restart is idempotent); anything else needs a person.
                    since = _moment(rollback["restart_since"]) or _now()
                    if (exc.retryable or exc.code in _TRANSIENT_SSH) and (
                        _now() - since <= _RESTART_TIMEOUT
                    ):
                        await self.steps.wait(
                            operation,
                            "rolling_back",
                            "Retrying the restart of the Host on its original node.",
                        )
                        return
                if deployed is None or not deployed.ready:
                    rollback["restart_since"] = None
                    await self.steps.checkpoint(operation, "rolling_back", {"rollback": rollback})
                    await self._block(
                        operation,
                        slot,
                        "rotation_rollback_failed",
                        "The Host could not be restarted on its original node.",
                        critical=True,
                    )
                    return
                rollback.update(restart_completed=True, restart_completed_at=_now().isoformat())
                await self.steps.checkpoint(operation, "rolling_back", {"rollback": rollback})
            if not await self._source_is_back(operation, allocation):
                return
        stopped = result.get("source_stopping") or result.get("source_stopped")
        undone = {
            # It was started again and serves, so it holds everything itself.
            **({"last_copy": None, "last_copy_asked": None} if stopped else {}),
            "hold_set": False,
            "source_stopping": False,
            "source_stopped": False,
            "final_copied": False,
            "target_started": False,
            "refreshed_at": None,
        }
        if any(result.get(key) for key in undone):
            # The original node serves. Saved before claims resume, so an error from here on
            # is not taken for one that left the Host stopped.
            await self.steps.checkpoint(operation, "rolling_back", undone)
        await self.repository.set_rotation_hold(
            host=slot["host"],
            allocation_id=allocation["id"],
            source_id=operation["id"],
            scope=None,
            **self.steps.fence(operation),
        )
        await self._revoke_after_rollback(operation, source, candidate)
        await self.steps.checkpoint(operation, "releasing_candidate", {"rollback": None})
        await self._fail_candidate(
            operation,
            slot,
            result["candidate"],
            rollback["class"],
            rollback["code"],
            restarted=bool(stopped),
        )

    async def _revoke_after_rollback(
        self, operation: dict[str, Any], source: NodeObservation, candidate: dict[str, Any]
    ) -> None:
        """Withdraw the transfer key from a replacement that will not take over.

        Its release may wait or fail, and until then the source could keep writing to
        it. A failure is only logged: releasing the node removes the key too.
        """
        if not candidate.get("nodes"):
            return
        target, _, _ = self._target(operation, candidate)
        try:
            await self.bootstrap.revoke_transfer(source, target)
        except ProviderError as exc:
            logger.warning(
                "compute_rotation_rollback_revoke_failed",
                extra={"operation_id": operation["id"], "reason": exc.code},
            )

    # ---- the discard operation ------------------------------------------

    async def discard(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Release a replacement node that never took its Host over.

        Also ends any other acquisition given up before its provider made a resource,
        to free what the provider set aside for it.
        """
        given_up = allocation.get("observed_state") == "absent" and not allocation.get(
            "predecessor_id"
        )
        if not allocation.get("release_committed_at") and not given_up:
            committed = await self.repository.commit_candidate_release(
                allocation_id=allocation["id"], **self.steps.fence(operation)
            )
            if not committed["release_committed"]:
                await self.steps.wait(
                    operation,
                    "waiting_for_candidate",
                    "Waiting for the replacement node's own work to stop.",
                )
                return
            allocation = await self.steps.allocation(allocation["id"])
        if allocation.get("observed_state") == "terminated":
            # Its own acquisition deletes a node the provider failed. CloudLab no longer shows
            # a deleted experiment, and the 404 for reading it again would block this release.
            await self.reconciler.release.released(
                operation,
                recorded_evidence(operation, allocation),
                "The replacement node had already ended.",
            )
            return
        # The cancelled acquisition may hold the only record of the experiment.
        ref = await self.reconciler.release.provider_resource(allocation)
        if ref is None:
            await self.reconciler.release.release_unacquired(operation, allocation)
            await self.repository.observe_allocation(
                allocation_id=allocation["id"],
                observation={
                    "observed_state": "absent",
                    "expiration_known": False,
                    "scope_complete": True,
                },
                **self.steps.fence(operation),
            )
            await self.reconciler.release.released(
                operation, NEVER_CREATED, "The provider never created this server."
            )
            return
        # It never ran its Host, so its node scope needs no review.
        observation = await self.reconciler.release.delete_by_identity(operation, allocation, ref)
        if observation.state != "terminated":
            await self.reconciler.release.confirming(operation, allocation, ref)
            return
        await self.reconciler.save_observation(operation, allocation, observation)
        await self.reconciler.release.released(
            operation,
            release_evidence(operation, observation),
            "The replacement node was released.",
        )

    # ---- shared ----------------------------------------------------------

    def _source(
        self, operation: dict[str, Any], allocation: dict[str, Any], slot: dict[str, Any]
    ) -> tuple[NodeObservation, DeploymentProfile, BootstrapIntent]:
        node = next(n for n in allocation["nodes"] if n["id"] == slot["node_id"])
        return (
            self.reconciler.node_observation(node),
            DeploymentProfile.model_validate(allocation["deployment_profile"]),
            self.reconciler.bootstrap_intent(operation, allocation, node),
        )

    def _target(
        self, operation: dict[str, Any], candidate: dict[str, Any]
    ) -> tuple[NodeObservation, DeploymentProfile, BootstrapIntent]:
        node = candidate["nodes"][0]
        return (
            self.reconciler.node_observation(node),
            DeploymentProfile.model_validate(candidate["deployment_profile"]),
            self.reconciler.bootstrap_intent(operation, candidate, node),
        )

    async def _block(
        self,
        operation: dict[str, Any],
        slot: dict[str, Any] | None,
        code: str,
        message: str,
        *,
        critical: bool = False,
        last_copy: dict[str, str] | None = None,
    ) -> None:
        """Stop for an administrator, first letting the original node serve again.

        ``last_copy`` is what a cancel has to acknowledge. It is saved first, and also when the move
        stops for another reason, or an error on the way would let a cancel delete that copy unseen.
        """
        last_copy = last_copy or await self.ended_source.unsaid_last_copy(operation)
        if last_copy is not None:
            await self.steps.checkpoint(operation, operation["step"], {"last_copy": last_copy})
        result = operation.get("result") or {}
        if (
            slot is not None
            and not result.get("source_stopping")
            and not result.get("source_stopped")
        ):
            # A run cut short between two writes must never leave ``hold_set`` with claims
            # open. So the pause is stored before that mark and lifted after it, and lifted
            # here whatever the mark says.
            await self.steps.checkpoint(operation, operation["step"], {"hold_set": False})
            await self.repository.set_rotation_hold(
                host=slot["host"],
                allocation_id=operation["allocation_id"],
                source_id=operation["id"],
                scope=None,
                **self.steps.fence(operation),
            )
        await self.steps.alert(
            operation,
            "compute_rotation_failed" if critical else "compute_rotation_blocked",
            host=slot["host"] if slot else operation["allocation_id"],
            reason=code,
        )
        await self.steps.finish(
            operation,
            "blocked",
            operation["step"],
            message,
            result={
                "blocked_reasons": [{"code": code, "message": message}],
                "attempt_floor": len(result.get("attempts") or []),
                # A retry has all its tries again.
                "interruptions": None,
            },
        )

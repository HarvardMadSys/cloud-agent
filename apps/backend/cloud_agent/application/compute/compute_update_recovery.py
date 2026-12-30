"""What a Host update does after a deployment that failed, or whose answer was lost."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import moment, now as _now
from cloud_agent.application.compute.compute_creation_progress import (
    HOST_NOT_ANSWERING,
    host_look,
    host_overdue,
)
from cloud_agent.domain.compute import (
    HOST_DISK_FULL,
    bootstrap_reasons,
    rotation_switching,
)
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS

if TYPE_CHECKING:
    from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
    from cloud_agent.ports.external.compute_provider import NodeObservation
    from cloud_agent.ports.external.host_bootstrap import (
        BootstrapIntent,
        BootstrapResult,
        DeploymentProfile,
    )

# Prepare can fail without draining. An administrator's retry clears the counter.
_RELEASE_ATTEMPTS = 3
_ROOM_RETRY_SECONDS = 600
# In an update's result while a deployment may have replaced the running Host and its outcome is
# not known. Such an update goes on with the Host offline, which may be that deployment's doing.
# In the parameters of the next release's update when it follows one that ended like that.
ROLLOUT_UNANSWERED = "rollout_unanswered"
# In the result of an update that put the previous release back and does not know whether that
# worked. It finds that out before it does anything else.
RESTORE_UNANSWERED = "restore_unanswered"
# Why the new release failed, in the result of an update that puts the previous one back.
_ROLLOUT_REASONS = "rollout_reasons"
# The step of an update that ended because its Host was removed. One enrolled again is updated.
HOST_REMOVED = "host_removed"


def rollout_unanswered(upgrade: dict[str, Any]) -> bool:
    """Whether this update, or the unfinished one it follows, may have taken its Host down."""
    return bool(
        (upgrade.get("result") or {}).get(
            ROLLOUT_UNANSWERED, (upgrade.get("parameters") or {}).get(ROLLOUT_UNANSWERED)
        )
    )


def _moves(rotation: dict[str, Any], *, restores: bool) -> bool:
    """Whether a move works on the server, or stopped with the Host down.

    One that has not begun to stop the Host does not hold up an update that ``restores`` it.
    """
    state = rotation["state"]
    if (restores and state in {"pending", "running", "waiting"}) or state in {"blocked", "unknown"}:
        return rotation_switching(rotation.get("result") or {})
    return state in {"pending", "running", "waiting"}


def host_answers(host: dict[str, Any]) -> bool:
    """Whether the Host is up, also when an administrator paused it.

    A silent Host leaves ``online`` by itself, but never ``draining``.
    """
    if host.get("status") != "draining":
        return host.get("status") == "online"
    last = moment(host.get("last_heartbeat_at"))
    return last is not None and (_now() - last).total_seconds() <= FRESH_AFTER_SECONDS


class ComputeUpdateRecovery:
    """Retries a rollout that changed nothing, and puts the previous release back after others."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps

    async def wait(
        self, operation: dict[str, Any], step: str, message: str, *, retry: float = 30
    ) -> None:
        """Look at the update again in ``retry`` seconds; alert once it waited too long."""
        await self._note_wait(operation, step)
        await self.steps.wait(operation, step, message, retry=retry)

    async def require_fresh_host(
        self, operation: dict[str, Any], host: dict[str, Any] | None
    ) -> None:
        """Refuse a Host the control plane cannot reach; alert once that lasted too long."""
        try:
            await self.reconciler.require_fresh_host(host)
        except ProviderError as exc:
            await self._note_wait(operation, exc.code)
            raise

    async def _note_wait(self, operation: dict[str, Any], cause: str) -> None:
        """Count how long the Host was waited for, which takes no new chats meanwhile.

        The update goes on, because it finishes by itself when the Host is back.
        """
        await self.steps.checkpoint(operation, operation["step"], host_look(operation, _now()))
        if host_overdue(operation):
            await self.steps.report_failing(operation, HOST_NOT_ANSWERING, f"waits: {cause}")

    async def ends_or_waits_for_admin(
        self, operation: dict[str, Any], host: dict[str, Any] | None
    ) -> bool:
        """End the update of a removed Host, and wait while a move works on its server.

        A deployment would start a Host that the move has stopped. Until the move stops it, a Host
        that an update took down is put back all the same: it may be down for long otherwise.
        """
        if host is not None and host.get("status") == "disabled":
            await self.steps.finish(
                operation, "cancelled", HOST_REMOVED, "The Host was removed, so it is not updated."
            )
            return True
        moves = await self.reconciler.repository.list_operations(
            allocation_id=operation["allocation_id"], kinds=["rotate"]
        )
        restores = bool((operation.get("result") or {}).get(RESTORE_UNANSWERED))
        if not any(_moves(move, restores=restores) for move in moves):
            return False
        await self.steps.wait(
            operation, "waiting_for_move", "Waiting for the move of this server.", retry=60
        )
        return True

    async def waits_for_host(self, operation: dict[str, Any], host: dict[str, Any]) -> bool:
        """Wait instead of deploying to a Host that is on its way out, or that does not answer.

        A deployment restarts the runner and the sandbox manager, which a removal needs to move the
        Host's sandboxes. The update goes on if the administrator resumes the Host.
        """
        if host.get("removal_requested_at"):
            await self.steps.wait(
                operation,
                "waiting_for_removal",
                "The Host is being removed and is not updated meanwhile.",
                retry=60,
            )
            return True
        if host_answers(host):
            return False
        await self.wait(
            operation,
            "waiting_for_heartbeat",
            "Waiting for the Host to be online before updating it.",
        )
        return True

    async def _wait_for_room(self, operation: dict[str, Any], deployed: BootstrapResult) -> None:
        """Alert, and try the same deployment again later: the node's disk is full.

        The next run goes on with the release that was refused. A Host that still serves was not
        taken down by it, so that run looks at the Host first.
        """
        untouched = {ROLLOUT_UNANSWERED: None} if deployed.advertising else {}
        await self.steps.report_failing(operation, HOST_DISK_FULL, f"waits: {HOST_DISK_FULL}")
        await self.steps.wait(
            operation,
            operation["step"],
            "The disk of the node is full. The update goes on once there is space on it.",
            result={**untouched, "blocked_reasons": bootstrap_reasons([HOST_DISK_FULL])},
            retry=_ROOM_RETRY_SECONDS,
        )

    async def recover(
        self,
        operation: dict[str, Any],
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        deployed: BootstrapResult,
    ) -> None:
        """Retry a rollout that left the previous generation up; otherwise restore it."""
        reasons = deployed.blocked_reasons
        if HOST_DISK_FULL in reasons:
            await self._wait_for_room(operation, deployed)
            return
        # Only an explicit dark host is restored: restoring one that still serves drains it.
        replaced = deployed.advertising is False
        if not replaced:
            if deployed.advertising is True:
                attempts = int(operation.get("result", {}).get("release_attempts") or 0) + 1
                if attempts < _RELEASE_ATTEMPTS:
                    await self.steps.wait(
                        operation,
                        "deploying",
                        "The rollout stopped before replacing the running generation.",
                        result={"release_attempts": attempts, ROLLOUT_UNANSWERED: None},
                        retry=300,
                    )
                    return
            await self.reconciler.bootstrap_blocked(operation, reasons)
            return
        if operation.get("result", {}).get("restore_attempted"):
            await self.reconciler.bootstrap_blocked(operation, reasons)
            return
        await self.restore(operation, node, profile, intent, reasons)

    async def restore(
        self,
        operation: dict[str, Any],
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        reasons: tuple[str, ...] = (),
    ) -> None:
        """Deploy the stored bundle again after a rollout that took the Host down.

        A run that does not learn how this ended leaves it to the next one. The new release has
        failed, and deploying it again would take a restored Host down.
        """
        # An earlier run may have finished it.
        again: dict[str, Any] = (
            {"resume": True} if operation["result"].get(RESTORE_UNANSWERED) else {}
        )
        failed = {_ROLLOUT_REASONS: bootstrap_reasons(reasons)} if reasons else {}
        await self.steps.checkpoint(
            operation,
            "restoring",
            {"restore_attempted": True, "deployed": False, RESTORE_UNANSWERED: True, **failed},
        )
        restored = await self.reconciler.bootstrap.deploy(
            node, profile, intent, None, prerequisites=False, reenroll=False, **again
        )
        # The mark ends with the same write as the update: a run that stops in between would leave
        # an update that deploys the failed release over the restored Host.
        if HOST_DISK_FULL in restored.blocked_reasons:
            await self._wait_for_room(operation, restored)
            return
        if not restored.ready:
            await self.reconciler.bootstrap_blocked(
                operation,
                restored.blocked_reasons or reasons,
                settled={RESTORE_UNANSWERED: None},
            )
            return
        result = operation["result"]
        waited = result.get("blocked_reasons") == bootstrap_reasons([HOST_DISK_FULL])
        # In place of what the restore itself waited for.
        settled = {"blocked_reasons": result.get(_ROLLOUT_REASONS) or []} if waited else {}
        await self.steps.finish(
            operation,
            "blocked",
            "restored",
            "The new release failed and the host is serving its previous release again.",
            result={
                "restored": True,
                ROLLOUT_UNANSWERED: None,
                RESTORE_UNANSWERED: None,
                **settled,
            },
        )

"""What a Host update does after a deployment that failed, or whose answer was lost."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_clock import now as _now
from cloud_agent.application.compute_creation_progress import (
    HOST_NOT_ANSWERING,
    host_look,
    host_overdue,
)
from cloud_agent.ports.external.compute_provider import ProviderError

if TYPE_CHECKING:
    from cloud_agent.application.compute_reconcile import ComputeReconciler
    from cloud_agent.ports.external.compute_provider import NodeObservation
    from cloud_agent.ports.external.host_bootstrap import (
        BootstrapIntent,
        BootstrapResult,
        DeploymentProfile,
    )

# Prepare can fail without draining. An administrator's retry clears the counter.
_RELEASE_ATTEMPTS = 3
# In an update's result while a deployment may have replaced the running Host and its outcome is
# not known. Such an update goes on with the Host offline, which may be that deployment's doing.
# In the parameters of the next release's update when it follows one that ended like that.
ROLLOUT_UNANSWERED = "rollout_unanswered"
# In the result of an update that put the previous release back and does not know whether that
# worked. It finds that out before it does anything else.
RESTORE_UNANSWERED = "restore_unanswered"


def rollout_unanswered(upgrade: dict[str, Any]) -> bool:
    """Whether this update, or the unfinished one it follows, may have taken its Host down."""
    return bool(
        (upgrade.get("result") or {}).get(
            ROLLOUT_UNANSWERED, (upgrade.get("parameters") or {}).get(ROLLOUT_UNANSWERED)
        )
    )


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
        await self.steps.checkpoint(
            operation,
            "restoring",
            {"restore_attempted": True, "deployed": False, RESTORE_UNANSWERED: True},
        )
        restored = await self.reconciler.bootstrap.deploy(
            node, profile, intent, None, prerequisites=False, reenroll=False, **again
        )
        # The mark ends with the same write as the update: a run that stops in between would leave
        # an update that deploys the failed release over the restored Host.
        if not restored.ready:
            await self.reconciler.bootstrap_blocked(
                operation,
                restored.blocked_reasons or reasons,
                settled={RESTORE_UNANSWERED: None},
            )
            return
        await self.steps.finish(
            operation,
            "blocked",
            "restored",
            "The new release failed and the host is serving its previous release again.",
            result={"restored": True, ROLLOUT_UNANSWERED: None, RESTORE_UNANSWERED: None},
        )

"""Extend a server's lease to a fixed end, and find out whether the provider did it."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import moment, now as _now
from cloud_agent.application.compute.compute_renewal import CONFIRMATION, not_needed, repeats_now
from cloud_agent.ports.external.compute_provider import ExtendRequest, ProviderError
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

if TYPE_CHECKING:
    from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
    from cloud_agent.ports.external.compute_provider import ResourceObservation


class ComputeExtension:
    """The extend workflow, executed by the compute reconciler."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps

    async def run(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Ask for the operation's lease end once, then wait until a read shows it."""
        self.reconciler.commands._require_managed(allocation, "extend")
        request = ExtendRequest.model_validate(
            {key: operation["parameters"][key] for key in ("target_expires_at", "reason")}
        )
        observation = await self.reconciler.inspect(operation, allocation)
        if await self._granted(operation, request, observation):
            return
        if observation.state == "terminated":
            raise ProviderError("resource_terminated", "The resource can no longer be renewed")
        asked = operation.get("result") or {}
        if asked.get("extension_requested") and not repeats_now(asked, observation, _now()):
            # A known smaller deadline is a partial approval, not a reason to add more time.
            initial = moment(operation.get("result", {}).get("extension_initial_expires_at"))
            progressed = (
                initial is not None
                and observation.expires_at is not None
                and observation.expires_at > initial
            )
            requested_at = datetime.fromisoformat(asked["extension_requested_at"])
            if operation.get("result", {}).get("extension_response_received") or progressed:
                await self.steps.finish(
                    operation,
                    "blocked",
                    "partial_extension",
                    "The provider approved a shorter lease than requested.",
                    result={
                        "external_pending": False,
                        "extension_requested": False,
                        "extension_response_received": False,
                        "actual_expires_at": observation.expires_at.isoformat()
                        if observation.expires_at
                        else None,
                    },
                )
            elif _now() - requested_at >= CONFIRMATION:
                # Stop holding the allocation's other work: the target is absolute, so a
                # retry may safely send the same request again.
                message = (
                    "The provider neither applied nor refused the extension. "
                    "Check the provider, then retry to request the same expiration."
                )
                await self.steps.finish(
                    operation,
                    "blocked",
                    "extension_unconfirmed",
                    message,
                    result={
                        "external_pending": False,
                        "extension_requested": False,
                        "extension_response_received": False,
                        "blocked_reasons": [{"code": "extension_unconfirmed", "message": message}],
                    },
                )
            else:
                await self.steps.wait(
                    operation,
                    "confirming_extension",
                    "Waiting to confirm the previous extension request.",
                    result={"external_pending": True},
                )
            return
        reason = not_needed(operation, allocation, observation.expires_at, _now())
        if reason is not None:
            await self.steps.finish(
                operation,
                "succeeded",
                "not_needed",
                reason,
                result={
                    "external_pending": False,
                    "extension_requested": False,
                    "blocked_reasons": [],
                },
            )
            return
        await self.steps.checkpoint(
            operation,
            "extending",
            {
                "extension_requested": True,
                "extension_requested_at": _now().isoformat(),
                "external_pending": True,
                "extension_response_received": False,
                "extension_initial_expires_at": observation.expires_at.isoformat()
                if observation.expires_at
                else None,
            },
        )
        provider = self.reconciler.commands.registry.get(allocation["provider_id"]).provider
        try:
            receipt = await provider.extend(self.reconciler.resource_ref(allocation), request)
        except (ProviderError, ComputeSecretError) as exc:
            if getattr(exc, "code", "credential_unavailable") != "result_unknown":
                await self.steps.checkpoint(
                    operation,
                    "extension_rejected",
                    {"extension_requested": False, "external_pending": False},
                )
            raise
        await self.steps.checkpoint(
            operation,
            "confirming_extension",
            {"extension_response_received": receipt.outcome == "confirmed"},
        )
        observed = receipt.observation or await provider.inspect(
            self.reconciler.resource_ref(allocation)
        )
        await self.reconciler.save_observation(operation, allocation, observed)
        if not await self._granted(operation, request, observed):
            await self.steps.wait(
                operation,
                "confirming_extension",
                "Extension submitted; waiting for the actual expiration.",
                result={"external_pending": True},
            )

    async def _granted(
        self, operation: dict[str, Any], request: ExtendRequest, observation: ResourceObservation
    ) -> bool:
        """Finish the extension if the observed lease end satisfies the request."""
        if observation.expires_at is None or not request.granted_by(observation.expires_at):
            return False
        await self.steps.finish(
            operation,
            "succeeded",
            "extended",
            "Provider confirmed the requested expiration.",
            result={
                "target_expires_at": request.target_expires_at.isoformat(),
                "actual_expires_at": observation.expires_at.isoformat(),
                "external_pending": False,
                "blocked_reasons": [],
            },
        )
        return True

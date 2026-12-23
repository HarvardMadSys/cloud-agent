"""Release a committed allocation's provider resource and keep the proof it ended on."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.compute import ADMINISTRATOR_STATED_GONE
from cloud_agent.ports.external.compute_provider import (
    ProviderError,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

if TYPE_CHECKING:
    from cloud_agent.application.compute_reconcile import ComputeReconciler
    from cloud_agent.ports.external.compute_provider import ComputeProvider

logger = logging.getLogger(__name__)

#: The raw state of a resource taken as ended because its own lease ran out.
EXPIRED_NOT_FOUND = "expired_not_found"
NEVER_CREATED: dict[str, Any] = {"source": "never_created"}


def observed_evidence(source: str, observation: ResourceObservation) -> dict[str, Any]:
    """The safe facts of one provider observation."""
    evidence: dict[str, Any] = {
        "source": source,
        "external_id": observation.ref.external_id,
        "observed_at": observation.observed_at.isoformat(),
    }
    if observation.provider_http_status is not None:
        evidence["http_status"] = observation.provider_http_status
    return evidence


def recorded_receipt(operation: dict[str, Any], external_id: str) -> dict[str, Any] | None:
    """This operation's saved DELETE acknowledgement of exactly this resource."""
    evidence = (operation.get("result") or {}).get("release_evidence")
    if (
        isinstance(evidence, dict)
        and evidence.get("source") == "delete_acknowledged"
        and evidence.get("operation_id") == operation["id"]
        and evidence.get("external_id") == external_id
        and isinstance(evidence.get("observed_at"), str)
    ):
        return evidence
    return None


def acknowledged_release(operation: dict[str, Any], ref: ResourceRef) -> ResourceObservation | None:
    """The terminal observation a saved DELETE acknowledgement of ``ref`` stands for."""
    receipt = recorded_receipt(operation, ref.external_id)
    if receipt is None:
        return None
    return ResourceObservation(
        ref=ref,
        state="terminated",
        raw_state="delete_acknowledged",
        observed_at=datetime.fromisoformat(receipt["observed_at"]),
        provider_http_status=receipt.get("http_status"),
        lease_known=True,
        scope_complete=True,
    )


def release_evidence(operation: dict[str, Any], observation: ResourceObservation) -> dict[str, Any]:
    """What a terminal observation proves: this operation's DELETE answer, or the read."""
    receipt = recorded_receipt(operation, observation.ref.external_id)
    if receipt is not None:
        return receipt
    source = (
        "expired_not_found" if observation.raw_state == EXPIRED_NOT_FOUND else "provider_terminal"
    )
    return observed_evidence(source, observation)


def recorded_evidence(
    operation: dict[str, Any], allocation: dict[str, Any]
) -> dict[str, Any] | None:
    """What an allocation already recorded as terminal ended on, if it was the provider."""
    external_id = allocation.get("external_id")
    if not external_id:
        return NEVER_CREATED if allocation.get("observed_state") == "absent" else None
    receipt = recorded_receipt(operation, external_id)
    if receipt is not None:
        return receipt
    provider_state = allocation.get("provider_state")
    if provider_state in {EXPIRED_NOT_FOUND, "delete_acknowledged", ADMINISTRATOR_STATED_GONE}:
        source = provider_state
    elif allocation.get("observed_state") == "terminated":
        source = "provider_terminal"
    else:
        return None
    observed_at = allocation.get("observed_at")
    evidence = {"source": source, "external_id": external_id}
    if isinstance(observed_at, datetime):
        evidence["recorded_at"] = observed_at.isoformat()
    return evidence


class ComputeRelease:
    """The provider half of a retirement, after its local release has committed."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps

    async def released(
        self,
        operation: dict[str, Any],
        evidence: dict[str, Any] | None,
        message: str = "Provider confirmed that the resource is terminated.",
    ) -> None:
        """Finish the release on its proof."""
        result: dict[str, Any] = {"external_pending": False, "blocked_reasons": []}
        if evidence is not None:
            result["release_evidence"] = evidence
        await self.steps.finish(operation, "succeeded", "released", message, result=result)

    async def keep_receipt(
        self, operation: dict[str, Any], ref: ResourceRef, receipt: ProviderReceipt
    ) -> None:
        """Save a DELETE acknowledgement of ``ref`` before anything after it can fail."""
        observation = receipt.observation
        if (
            receipt.outcome != "confirmed"
            or observation is None
            or observation.state != "terminated"
            or observation.raw_state != "delete_acknowledged"
            or observation.ref.external_id != ref.external_id
        ):
            return
        evidence = {
            **observed_evidence("delete_acknowledged", observation),
            "operation_id": operation["id"],
        }
        await self.steps.checkpoint(operation, operation["step"], {"release_evidence": evidence})

    async def committed(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Delete the committed allocation's resource, or finish on proof it is gone."""
        r = self.reconciler
        if allocation.get("observed_state") in {"terminated", "absent"}:
            # Terminal proof is final: a later read can only be stale.
            await self.released(operation, recorded_evidence(operation, allocation))
            return
        ref = r.resource_ref(allocation)
        acknowledged = acknowledged_release(operation, ref)
        if acknowledged is not None:
            # This operation's DELETE was answered; it is not sent again.
            await r.save_observation(operation, allocation, acknowledged)
            await self.released(operation, release_evidence(operation, acknowledged))
            return
        provider = r.commands.registry.get(allocation["provider_id"]).provider
        # The commit already passed the inventory and fencing gates, so nothing may delay
        # the first DELETE. Once submitted, its unknown outcome is observed before replay;
        # only a proven rejection clears this marker below.
        if operation.get("result", {}).get("release_requested"):
            observation = await r.inspect(operation, allocation)
            if observation.state == "terminated":
                await self.released(operation, release_evidence(operation, observation))
                return
            if observation.state != "ready":
                await self.steps.wait(
                    operation,
                    "confirming_release",
                    "Release was submitted; checking provider state before declaring success.",
                    result={"external_pending": True},
                )
                return
        await self.steps.checkpoint(
            operation, "releasing", {"release_requested": True, "external_pending": True}
        )
        try:
            receipt = await provider.release(ref, r.operation_intent(operation, allocation))
        except (ProviderError, ComputeSecretError) as exc:
            if getattr(exc, "code", "credential_unavailable") != "result_unknown":
                await self.steps.checkpoint(
                    operation,
                    "release_rejected",
                    {"release_requested": False, "external_pending": False},
                )
            raise
        await self.keep_receipt(operation, ref, receipt)
        observation = receipt.observation or await provider.inspect(ref)
        await r.save_observation(operation, allocation, observation)
        if observation.state == "terminated":
            await self.released(operation, release_evidence(operation, observation))
        else:
            await self.steps.wait(
                operation,
                "confirming_release",
                "Waiting for provider termination confirmation.",
                result={"external_pending": True},
            )

    async def absent_resource(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Finish retirement of a server whose provider resource was never observed.

        No Host ran there: deployment starts only on a node an observation recorded.
        """
        ref = await self.provider_resource(allocation)
        if ref is not None:
            observation = await self.delete_by_identity(operation, allocation, ref)
            if observation.state != "terminated":
                await self.steps.wait(
                    operation,
                    "confirming_release",
                    "Waiting for provider termination confirmation.",
                    result={"external_pending": True},
                )
                return
            await self.reconciler.save_observation(operation, allocation, observation)
            await self.released(operation, release_evidence(operation, observation))
            return
        await self.release_unacquired(operation, allocation)
        await self.reconciler.repository.observe_allocation(
            allocation_id=allocation["id"],
            observation={
                "observed_state": "absent",
                "provider_state": "not_created",
                "scope_complete": True,
                "expiration_known": False,
            },
            **self.steps.fence(operation),
        )
        await self.released(
            operation,
            NEVER_CREATED,
            "No provider resource exists for this server, so it was released locally.",
        )

    async def release_unacquired(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> None:
        """Have the provider free what the acquisition set aside before any resource.

        A refusal no retry can change is logged and the release goes on: waiting
        would keep the server forever.
        """
        provider = self.reconciler.commands.registry.get(allocation["provider_id"]).provider
        try:
            await provider.release_unacquired(
                self.reconciler.operation_intent(operation, allocation)
            )
        except (ProviderError, ComputeSecretError) as exc:
            # An unknown outcome may have freed nothing: only a refusal moves on.
            if getattr(exc, "retryable", False) or getattr(exc, "code", "") == "result_unknown":
                raise
            logger.warning(
                "Provider could not free what an acquisition set aside",
                extra={
                    "event": "compute_unacquired_release_skipped",
                    "allocation_id": allocation["id"],
                    "reason": getattr(exc, "code", "credential_unavailable"),
                },
            )

    async def provider_resource(self, allocation: dict[str, Any]) -> ResourceRef | None:
        """The provider resource of this allocation, or None if none was ever named."""
        if allocation.get("external_id"):
            return self.reconciler.resource_ref(allocation)
        for prior in await self.reconciler.repository.list_operations(
            allocation_id=allocation["id"], kinds=["acquire", "import"]
        ):
            result = prior.get("result") or {}
            if result.get("resource_ref"):
                return ResourceRef.model_validate(result["resource_ref"])
            named = result.get("external_id") or result.get("resolved_external_id")
            if named:
                return ResourceRef(external_id=named, config=allocation["configuration"])
        return None

    async def delete_by_identity(
        self, operation: dict[str, Any], allocation: dict[str, Any], ref: ResourceRef
    ) -> ResourceObservation:
        """Delete one resource by its exact identity and return what the provider reports."""
        acknowledged = acknowledged_release(operation, ref)
        if acknowledged is not None:
            return acknowledged
        provider = self.reconciler.commands.registry.get(allocation["provider_id"]).provider
        observation = await self._read(provider, allocation, ref)
        if observation.state != "terminated":
            await self.steps.checkpoint(
                operation, "releasing", {"release_requested": True, "external_pending": True}
            )
            receipt = await provider.release(
                ref, self.reconciler.operation_intent(operation, allocation)
            )
            await self.keep_receipt(operation, ref, receipt)
            observation = receipt.observation or await self._read(provider, allocation, ref)
        return observation

    async def _read(
        self, provider: ComputeProvider, allocation: dict[str, Any], ref: ResourceRef
    ) -> ResourceObservation:
        """Read a resource; one the provider no longer shows ended once its own lease ran out."""
        try:
            return await provider.inspect(ref)
        except ProviderError as exc:
            expired = self.reconciler._expired_absence(allocation, exc)
            if expired is None:
                raise
            return expired

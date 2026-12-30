"""Release a committed allocation's provider resource and keep the proof it ended on."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import moment as _moment, now as _now
from cloud_agent.application.compute.compute_gone import (
    NOT_FOUND_AFTER_DELETE,
    NOT_SHOWN,
    SHOWN_TO,
    gone_observation,
    shown_to,
)
from cloud_agent.application.compute.compute_steps import name_at_provider
from cloud_agent.domain.compute import ADMINISTRATOR_STATED_GONE
from cloud_agent.ports.external.compute_provider import (
    ProviderError,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

if TYPE_CHECKING:
    from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
    from cloud_agent.ports.external.compute_provider import ComputeProvider

logger = logging.getLogger("cloud_agent.application.compute_release")

#: The raw state of a resource taken as ended because its own lease ran out.
EXPIRED_NOT_FOUND = "expired_not_found"
NEVER_CREATED: dict[str, Any] = {"source": "never_created"}
#: How long a DELETE whose answer was lost is given to act on a broken server before another.
_ASK_AGAIN = timedelta(minutes=5)
#: How long a deletion may stay unconfirmed before an alert.
_UNCONFIRMED = timedelta(minutes=30)
_RELEASE_UNCONFIRMED = "release_unconfirmed"


def _asked_now(operation: dict[str, Any]) -> dict[str, Any]:
    """What to save before a DELETE is sent: that it is, and when this one and the first were."""
    now = _now().isoformat()
    first = (operation.get("result") or {}).get("release_first_requested_at")
    return {
        "release_requested": True,
        "release_requested_at": now,
        "release_first_requested_at": first or now,
        "external_pending": True,
    }


def _requested_first(operation: dict[str, Any], allocation: dict[str, Any]) -> datetime | None:
    """When the deletion was first requested; that of an older release began with its commit."""
    first = (operation.get("result") or {}).get("release_first_requested_at")
    return _moment(first or allocation.get("release_committed_at"))


def _not_deleting(operation: dict[str, Any], observation: ResourceObservation) -> bool:
    """Whether a read after a DELETE shows that it did not arrive, so that it is sent again.

    A broken server looks the same while its deletion begins, so that one is given time first,
    and so is a ready one from the second repetition on.
    """
    result = operation.get("result") or {}
    asked_at = _moment(result.get("release_requested_at"))
    waited = asked_at is None or _now() - asked_at >= _ASK_AGAIN
    if observation.state == "ready":
        return waited or asked_at == _moment(result.get("release_first_requested_at"))
    return observation.state in {"failed", "unknown"} and waited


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
    unseen = observation.raw_state in {EXPIRED_NOT_FOUND, NOT_FOUND_AFTER_DELETE}
    return observed_evidence(observation.raw_state if unseen else "provider_terminal", observation)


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
    if provider_state in {
        EXPIRED_NOT_FOUND,
        NOT_FOUND_AFTER_DELETE,
        "delete_acknowledged",
        ADMINISTRATOR_STATED_GONE,
    }:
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
        # only a proven rejection clears this marker below. A replay names the same resource ID.
        replay, broken = bool((operation.get("result") or {}).get("release_requested")), False
        if replay:
            observation = await r.inspect(operation, allocation)
            if observation.state == "terminated":
                await self.released(operation, release_evidence(operation, observation))
                return
            if not _not_deleting(operation, observation):
                await self.confirming(operation, allocation, ref)
                return
            broken = observation.state != "ready"
            await self._report_unconfirmed(operation, allocation, ref)
        await self.steps.checkpoint(operation, "releasing", _asked_now(operation))
        try:
            receipt = await provider.release(ref, r.operation_intent(operation, allocation))
        except (ProviderError, ComputeSecretError) as exc:
            code = getattr(exc, "code", "credential_unavailable")
            if broken and code == "request_rejected":
                # The first DELETE may be at work: CloudLab refuses another one meanwhile.
                await self.confirming(operation, allocation, ref)
                return
            if code != "result_unknown" and not replay:
                # A refused repetition says nothing about the first DELETE, whose mark stays.
                await self.steps.checkpoint(
                    operation,
                    "release_rejected",
                    {"release_requested": False, "external_pending": False},
                    drop=("release_requested_at", "release_first_requested_at"),
                )
            raise
        await self.keep_receipt(operation, ref, receipt)
        observation = receipt.observation or await provider.inspect(ref)
        await r.save_observation(operation, allocation, observation)
        if observation.state == "terminated":
            await self.released(operation, release_evidence(operation, observation))
        else:
            await self.confirming(operation, allocation, ref)

    async def confirming(
        self, operation: dict[str, Any], allocation: dict[str, Any], ref: ResourceRef
    ) -> None:
        """Look again soon whether ``ref`` is gone; alert once when that takes long."""
        message = await self._report_unconfirmed(operation, allocation, ref)
        await self.steps.wait(
            operation,
            "confirming_release",
            message or "The deletion was requested. Waiting for the provider to confirm it.",
            result={"external_pending": True},
        )

    async def _report_unconfirmed(
        self, operation: dict[str, Any], allocation: dict[str, Any], ref: ResourceRef
    ) -> str | None:
        """Alert once, and return what to tell, when a requested deletion takes long."""
        first = _requested_first(operation, allocation)
        if first is None or _now() - first < _UNCONFIRMED:
            return None
        minutes = int(_UNCONFIRMED.total_seconds() // 60)
        there = (
            f"Look for {name_at_provider({**allocation, 'external_id': ref.external_id})}, "
            "and delete it if it is still there: it may cost money until then"
        )
        await self.steps.report_failing(
            operation,
            _RELEASE_UNCONFIRMED,
            f"waits: the provider has not confirmed the deletion for {minutes} minutes. {there}",
        )
        return f"The provider has not confirmed the deletion for {minutes} minutes. {there}."

    async def absent_resource(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Finish retirement of a server whose provider resource was never observed.

        No Host ran there: deployment starts only on a node an observation recorded.
        """
        ref = await self.provider_resource(allocation)
        if ref is not None:
            observation = await self.delete_by_identity(operation, allocation, ref)
            if observation.state != "terminated":
                await self.confirming(operation, allocation, ref)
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
        observation = await self._read(provider, operation, allocation, ref)
        if observation is not None and observation.state == "terminated":
            return observation
        if (operation.get("result") or {}).get("release_first_requested_at"):
            await self._report_unconfirmed(operation, allocation, ref)
        marks = _asked_now(operation)
        if observation is not None:
            marks[SHOWN_TO] = shown_to(allocation, ref)
        await self.steps.checkpoint(operation, "releasing", marks)
        observation = await self.send_delete(
            provider, operation, allocation, ref, seen=observation is not None
        ) or await self._read(provider, operation, allocation, ref)
        if observation is not None:
            return observation
        if not await self.reconciler.gone.accept(operation, allocation, provider, ref):
            raise ProviderError(
                NOT_SHOWN,
                "The account changed while this server was released, so that the provider does not "
                "show it is no proof",
            )
        return gone_observation(ref)

    async def send_delete(
        self,
        provider: ComputeProvider,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        ref: ResourceRef,
        *,
        seen: bool = True,
    ) -> ResourceObservation | None:
        """Send the DELETE and save its acknowledgement; None if a read has to tell the outcome.

        CloudLab rejects it while it removes an experiment that it could not place, so for a
        server that never had a node a rejection is no refusal. After any other refusal a 404 does
        not answer this DELETE, and may mean that the account sees less than before. One exception
        is a DELETE that did not get through to a server no longer shown before it (not ``seen``):
        an earlier one may have ended it.
        """
        try:
            receipt = await provider.release(
                ref, self.reconciler.operation_intent(operation, allocation)
            )
        except (ProviderError, ComputeSecretError) as exc:
            unplaced = await self.reconciler.gone.never_placed(operation, allocation, provider, ref)
            if unplaced and getattr(exc, "code", "") == "request_rejected":
                return None
            retryable = getattr(exc, "retryable", False)
            if (seen and not unplaced) or not retryable:
                refused = not retryable and getattr(exc, "code", "") != "result_unknown"
                await self.steps.checkpoint(
                    operation,
                    operation["step"],
                    {SHOWN_TO: None},
                    # The next DELETE is the first of a new count.
                    drop=("release_first_requested_at",) if refused else (),
                )
            raise
        await self.keep_receipt(operation, ref, receipt)
        return receipt.observation

    async def _read(
        self,
        provider: ComputeProvider,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        ref: ResourceRef,
    ) -> ResourceObservation | None:
        """Read a resource; None if it is not shown and ``counts_as_gone`` lets that be enough.

        One the provider no longer shows ended once its own lease ran out.
        """
        try:
            return await provider.inspect(ref)
        except ProviderError as exc:
            expired = self.reconciler.expired_absence(allocation, exc)
            if expired is not None:
                return expired
            if exc.code != NOT_SHOWN or not await self.reconciler.gone.counts_as_gone(
                operation, allocation, provider, ref
            ):
                raise
            return None

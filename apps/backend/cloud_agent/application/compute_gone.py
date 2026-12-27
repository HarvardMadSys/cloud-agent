"""Servers taken as gone because their provider no longer showed them, and the looks that follow.

CloudLab accepts an experiment before it places a node in it. One that it cannot place it fails and
removes on its own, and from then on it answers 404. A 404 does not prove that an experiment ended,
but waiting for a proof that never comes would stop a move or the auto-scaling pool. So a 404 is
enough in the two cases of ``counts_as_gone``, in which no Host ever took work there.

If such an answer was wrong, the experiment goes on and costs money. The project's list is therefore
read again for an hour. An experiment that it shows is deleted once more, an alert is sent, and the
hour starts again.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_clock import now as _now
from cloud_agent.application.compute_creation_progress import provider_name
from cloud_agent.application.compute_steps import server_name
from cloud_agent.ports.external.compute_provider import (
    ProviderError,
    ResourceObservation,
    ResourceRef,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

if TYPE_CHECKING:
    from cloud_agent.application.compute_reconcile import ComputeReconciler
    from cloud_agent.ports.compute_resources import ComputeSchedulingSnapshot
    from cloud_agent.ports.external.compute_provider import ComputeProvider

#: The code of a read that the provider answered with 404.
NOT_SHOWN = "resource_visibility_unknown"
#: The raw state of a resource taken as ended because of ``counts_as_gone``.
NOT_FOUND_AFTER_DELETE = "not_found_after_delete"
#: The operation result that lists what was taken as gone. Each entry is written anew by the look
#: that learned something about it, and the newest one counts.
TAKEN_AS_GONE = "taken_as_gone"
#: The parameter that makes an ``inspect`` operation such a look.
LOOKS_FOR_GONE = "looks_for_gone"
#: The result of a release that saw its server, and with which account.
SHOWN_TO = "shown_to"

#: How long a server is looked for after the last time it was shown.
WATCH = timedelta(hours=1)
#: The first look waits, so that a list a little behind the reads raises no alert.
_FIRST_LOOK = timedelta(minutes=2)
_LOOK_SECONDS = 300
#: A provider that gives no list for this long ends the watch.
_WATCH_LIMIT = timedelta(hours=24)


def never_placed(
    operation: dict[str, Any], allocation: dict[str, Any], provider: ComputeProvider
) -> bool:
    """Whether the provider accepted this server and no read ever showed a node in it.

    Only for the work that ends such a server on its own: its acquisition, and the release that
    follows when a move gave it up.
    """
    capabilities = provider.capabilities()
    return (
        operation["kind"] in {"acquire", "discard"}
        and allocation.get("mode") == "provision"
        and allocation.get("management_mode") == "manage"
        and not allocation.get("nodes")
        and allocation.get("observed_state") != "ready"
        and capabilities.places_after_accepting
        and capabilities.lists_resources
        and capabilities.can_release
    )


def account_of(allocation: dict[str, Any], ref: ResourceRef) -> str:
    """The credential a read of ``ref`` uses now; saving a new one changes it."""
    return f"{ref.config.get('credential_ref')}:{allocation.get('connection_revision')}"


def counts_as_gone(
    operation: dict[str, Any],
    allocation: dict[str, Any],
    provider: ComputeProvider,
    ref: ResourceRef,
) -> bool:
    """Whether a 404 after a DELETE is enough to take the server as ended.

    It is for a server that never had a node. It is also for a replacement node that a move gave
    up, if this release read it with the same account before it sent the DELETE. The answer to that
    DELETE was then lost, and what the account can see has not changed.
    """
    if never_placed(operation, allocation, provider):
        return True
    return (
        operation["kind"] == "discard"
        and provider.capabilities().lists_resources
        and (operation.get("result") or {}).get(SHOWN_TO) == account_of(allocation, ref)
    )


def gone_observation(ref: ResourceRef) -> ResourceObservation:
    """The terminal observation that stands for the 404."""
    return ResourceObservation(
        ref=ref,
        state="terminated",
        raw_state=NOT_FOUND_AFTER_DELETE,
        observed_at=_now(),
        scope_complete=True,
    )


def taken_as_gone(operation: dict[str, Any], ref: ResourceRef) -> dict[str, Any]:
    """The result that has ``ref`` looked for; save it before anything relies on its end."""
    now = _now().isoformat()
    entry = {"resource_ref": ref.model_dump(mode="json"), "since": now, "at": now}
    return {TAKEN_AS_GONE: [*((operation.get("result") or {}).get(TAKEN_AS_GONE) or []), entry]}


def _watched(entries: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The newest entry of each resource whose watch has not ended."""
    newest: dict[str, dict[str, Any]] = {}
    for entry in sorted(entries, key=lambda item: datetime.fromisoformat(item["at"])):
        newest[entry["resource_ref"]["external_id"]] = entry
    return [
        entry
        for entry in newest.values()
        if not entry.get("closed") and now - datetime.fromisoformat(entry["since"]) < _WATCH_LIMIT
    ]


class ComputeGone:
    """Looks for servers that were taken as gone, and deletes one that is still there."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps
        self.commands = reconciler.commands
        self.repository = reconciler.repository

    async def queue_looks(self, snapshot: ComputeSchedulingSnapshot, now: datetime) -> set[str]:
        """Queue each look that is due; return the servers whose records it still needs."""
        rows = {row["id"]: row for row in snapshot.allocations}
        needed: set[str] = set()
        for found in snapshot.taken_as_gone:
            row = rows.get(found["allocation_id"])
            entries = _watched(found["entries"], now)
            if row is None or not entries:
                continue
            needed.add(row["id"])
            since = min(datetime.fromisoformat(entry["since"]) for entry in entries)
            if found["looking"] or now - since < _FIRST_LOOK:
                continue
            slot = int(now.timestamp()) // _LOOK_SECONDS
            await self.commands.queue_inspection(
                row, request_key=f"look:{row['id']}:{slot}", **{LOOKS_FOR_GONE: True}
            )
        return needed

    async def look(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Read the provider's list once for every server of this record taken as gone."""
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        found = await self.repository.taken_as_gone(allocation["id"])
        shown = False
        failure: str | None = None
        for entry in _watched([entry for row in found for entry in row["entries"]], _now()):
            ref = ResourceRef.model_validate(entry["resource_ref"])
            if _belongs_to(allocation, ref):
                continue
            try:
                if await provider.still_lists(ref):
                    shown = True
                    await self._delete_again(operation, allocation, provider, entry)
                elif _now() - datetime.fromisoformat(entry["since"]) >= WATCH:
                    await self._learned(operation, {**entry, "closed": True})
            except (ProviderError, ComputeSecretError) as exc:
                failure = getattr(exc, "code", "credential_unavailable")
        if failure is not None:
            message = (
                "The provider lists a server taken as deleted, and did not delete it again: "
                if shown
                else "The provider did not say whether it lists a server taken as deleted: "
            ) + f"{failure}."
        elif shown:
            message = "The provider still listed a server taken as deleted. It was deleted again."
        else:
            message = "The provider does not list the servers taken as deleted."
        await self.steps.finish(
            operation, "succeeded" if failure is None else "failed", "looked_for_gone", message
        )

    async def _delete_again(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        provider: ComputeProvider,
        entry: dict[str, Any],
    ) -> None:
        """Alert once, watch on from now, and send the DELETE.

        The watch is saved before the request, so that no error or restart ends it.
        """
        ref = ResourceRef.model_validate(entry["resource_ref"])
        if not entry.get("alerted"):
            await self.steps.alert(
                operation,
                "compute_operation_failing",
                host=server_name(allocation),
                reason=f"{provider_name(allocation.get('provider_id'))} lists a server again that "
                "was taken as deleted. It is deleted again. Look for "
                f"{ref.config.get('name') or allocation['name']} ({ref.external_id}) there, and "
                "delete it if it is still there: it may cost money until then",
                mark=f"compute_operation_failing:{ref.external_id}",
            )
        entry = {**entry, "since": _now().isoformat(), "alerted": True}
        await self._learned(operation, entry)
        receipt = await provider.release(
            ref, self.reconciler.operation_intent(operation, allocation)
        )
        if receipt.observation is not None and receipt.observation.state == "terminated":
            await self._learned(operation, {**entry, "closed": True})

    async def _learned(self, operation: dict[str, Any], entry: dict[str, Any]) -> None:
        """Save what this look learned about one server."""
        earlier = (operation.get("result") or {}).get(TAKEN_AS_GONE) or []
        await self.steps.checkpoint(
            operation,
            "looking_for_gone",
            {TAKEN_AS_GONE: [*earlier, {**entry, "at": _now().isoformat()}]},
        )


def _belongs_to(allocation: dict[str, Any], ref: ResourceRef) -> bool:
    """Whether the record uses this very resource, as after an administrator resolved it so."""
    return allocation.get("external_id") == ref.external_id and allocation.get(
        "observed_state"
    ) not in {"terminated", "absent"}

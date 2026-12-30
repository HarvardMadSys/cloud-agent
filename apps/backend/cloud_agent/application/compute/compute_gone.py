"""Servers taken as gone because their provider no longer showed them, and the looks that follow.

CloudLab accepts an experiment before it places a node in it. One that it cannot place it fails and
removes on its own, and from then on it answers 404. A 404 does not prove that an experiment ended,
but waiting for a proof that never comes would stop a move or the auto-scaling pool. So a 404 is
enough in the two cases of ``counts_as_gone``, in which no Host ever took work there.

If such an answer was wrong, the experiment goes on and costs money. The project's list is therefore
read again for an hour. An experiment that it shows is deleted once more, an alert is sent, and the
hour starts again. A list that cannot be read, or one read with another account, proves nothing: an
alert then asks an administrator to look.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import now as _now
from cloud_agent.application.compute.compute_creation_progress import provider_name
from cloud_agent.application.compute.compute_steps import server_name
from cloud_agent.domain.compute import prefers_node_types
from cloud_agent.ports.external.compute_provider import (
    ProviderError,
    ResourceObservation,
    ResourceRef,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

if TYPE_CHECKING:
    from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
    from cloud_agent.domain.compute_scheduling import ComputeSchedulingSnapshot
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
#: The result of an acquisition or a release that says which resource the provider showed it, and to
#: which account. None once the provider refused to delete it: a later 404 is then no answer to it.
SHOWN_TO = "shown_to"

#: How long a server is looked for after the last time it was shown.
WATCH = timedelta(hours=1)
#: The first look waits, so that a list a little behind the reads raises no alert.
_FIRST_LOOK = timedelta(minutes=2)
_LOOK_SECONDS = 300
#: Looks that prove nothing alert after this long, and end the watch after ``_WATCH_LIMIT``.
_UNREAD_ALERT = timedelta(hours=2)
_WATCH_LIMIT = timedelta(hours=24)


def shown_to(allocation: dict[str, Any], ref: ResourceRef) -> str:
    """The resource and the credential a read of it uses now.

    Only a new secret changes it: a new name or a check of the account leaves the stored one alone.
    """
    account = f"{ref.config.get('credential_ref')}:{allocation.get('connection_secret_hash')}"
    return f"{ref.external_id}@{account}"


def gone_observation(ref: ResourceRef) -> ResourceObservation:
    """The terminal observation that stands for the 404."""
    return ResourceObservation(
        ref=ref,
        state="terminated",
        raw_state=NOT_FOUND_AFTER_DELETE,
        observed_at=_now(),
        scope_complete=True,
    )


def _named(allocation: dict[str, Any], ref: ResourceRef) -> str:
    return f"{ref.config.get('name') or allocation['name']} ({ref.external_id})"


class ComputeGone:
    """Decides when a 404 ends a server, looks for it, and deletes it if it is still there."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps
        self.commands = reconciler.commands
        self.repository = reconciler.repository

    async def never_placed(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        provider: ComputeProvider,
        ref: ResourceRef,
    ) -> bool:
        """Whether the provider accepted this server and no read ever showed a node in it.

        Only for the work that ends such a server on its own: its acquisition, and the release that
        follows when a move gave it up. The same account must have created or seen it.
        """
        capabilities = provider.capabilities()
        if (
            operation["kind"] not in {"acquire", "discard"}
            or allocation.get("mode") != "provision"
            or allocation.get("management_mode") != "manage"
            or allocation.get("nodes")
            or allocation.get("observed_state") == "ready"
            or not capabilities.places_after_accepting
            or not capabilities.lists_resources
            or not capabilities.can_release
        ):
            return False
        acquired = await self._acquired(operation)
        if not _created_here(acquired):
            return False
        known = {**acquired, **(operation.get("result") or {})}
        if SHOWN_TO not in known:
            # Its create was answered before that was recorded. An acquisition with a preference
            # list went on to the next type then, and still does.
            return prefers_node_types(allocation.get("configuration") or {})
        return bool(known[SHOWN_TO] == shown_to(allocation, ref))

    async def counts_as_gone(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        provider: ComputeProvider,
        ref: ResourceRef,
    ) -> bool:
        """Whether a 404 after a DELETE is enough to take the server as ended.

        It is for a server that never had a node. It is also for a replacement node that a move
        gave up, if this release read it with the same account before it sent the DELETE. The
        answer to that DELETE was then lost, and what the account can see has not changed.
        """
        if await self.never_placed(operation, allocation, provider, ref):
            return True
        return (
            operation["kind"] == "discard"
            and provider.capabilities().lists_resources
            and (operation.get("result") or {}).get(SHOWN_TO) == shown_to(allocation, ref)
            and _created_here(await self._acquired(operation))
        )

    async def accept(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        provider: ComputeProvider,
        ref: ResourceRef,
    ) -> bool:
        """Take the 404 after a DELETE as the end if it is enough, and have the server looked for.

        The account is read again, because a new credential may have been saved since the run began.
        """
        allocation = await self.steps.allocation(allocation["id"])
        if not await self.counts_as_gone(operation, allocation, provider, ref):
            return False
        now = _now().isoformat()
        entry = {
            "resource_ref": ref.model_dump(mode="json"),
            "shown_to": shown_to(allocation, ref),
            "since": now,
        }
        await self._learned(operation, entry, operation["step"])
        return True

    async def _acquired(self, operation: dict[str, Any]) -> dict[str, Any]:
        """The result of the acquisition that this operation is or follows."""
        if operation["kind"] == "acquire":
            return operation.get("result") or {}
        prior = await self.repository.list_operations(
            allocation_id=operation["allocation_id"], kinds=["acquire"]
        )
        return (prior[0].get("result") or {}) if prior else {}

    async def queue_looks(self, snapshot: ComputeSchedulingSnapshot, now: datetime) -> set[str]:
        """Queue each look that is due; return the servers whose records it still needs."""
        rows = {row["id"]: row for row in snapshot.allocations}
        needed: set[str] = set()
        for found in snapshot.taken_as_gone:
            row = rows.get(found["allocation_id"])
            if row is None:
                continue
            needed.add(row["id"])
            since = min(datetime.fromisoformat(entry["since"]) for entry in found["entries"])
            if found["looking"] or now - since < _FIRST_LOOK:
                continue
            slot = int(now.timestamp()) // _LOOK_SECONDS
            await self.commands.queue_inspection(
                row, request_key=f"look:{row['id']}:{slot}", **{LOOKS_FOR_GONE: True}
            )
        return needed

    async def look(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Read the provider's list once for every server of this record taken as gone."""
        message = "The provider does not list the servers taken as deleted."
        failed = False
        for found in await self.repository.taken_as_gone(allocation["id"]):
            for entry in found["entries"]:
                told = await self._look_for(operation, allocation, entry)
                if told is not None:
                    message, refused = told
                    failed = failed or refused
        await self.steps.finish(
            operation, "failed" if failed else "succeeded", "looked_for_gone", message
        )

    async def _look_for(
        self, operation: dict[str, Any], allocation: dict[str, Any], entry: dict[str, Any]
    ) -> tuple[str, bool] | None:
        """Look for one server; what to say if it is there or nobody knows, and if that failed."""
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        ref = ResourceRef.model_validate(entry["resource_ref"])
        waited = _now() - datetime.fromisoformat(entry["since"])
        if _belongs_to(allocation, ref):
            await self._learned(operation, {**entry, "closed": True})
            return None
        try:
            listed = await provider.still_lists(ref)
            why = "it was read with another credential"
        except (ProviderError, ComputeSecretError) as exc:
            listed = False
            why = getattr(exc, "code", "credential_unavailable")
        else:
            if not listed and entry["shown_to"] == shown_to(allocation, ref):
                if waited >= WATCH:
                    await self._learned(operation, {**entry, "closed": True})
                return None
        if listed:
            return await self._delete_again(operation, allocation, provider, entry)
        if waited >= _UNREAD_ALERT and not entry.get("unread_alerted"):
            await self.steps.alert(
                operation,
                "compute_operation_failing",
                host=server_name(allocation),
                reason=f"{provider_name(allocation.get('provider_id'))}'s list does not say "
                f"whether a server taken as deleted is gone ({why}). Look for "
                f"{_named(allocation, ref)} there, and delete it if it is still there: it may cost "
                "money until then",
                mark=f"compute_operation_failing:unread:{ref.external_id}",
            )
            await self._learned(operation, {**entry, "unread_alerted": True})
        elif waited >= _WATCH_LIMIT:
            await self._learned(operation, {**entry, "closed": True})
        return f"The list does not say whether a server taken as deleted is gone: {why}.", True

    async def _delete_again(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        provider: ComputeProvider,
        entry: dict[str, Any],
    ) -> tuple[str, bool]:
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
                f"{_named(allocation, ref)} there, and "
                "delete it if it is still there: it may cost money until then",
                mark=f"compute_operation_failing:{ref.external_id}",
            )
        # This account saw it now, so its lists count from here on. The new watch alerts by itself
        # if they cannot be read.
        entry = {
            **{key: value for key, value in entry.items() if key != "unread_alerted"},
            "since": _now().isoformat(),
            "shown_to": shown_to(allocation, ref),
            "alerted": True,
        }
        await self._learned(operation, entry)
        try:
            receipt = await provider.release(
                ref, self.reconciler.operation_intent(operation, allocation)
            )
        except (ProviderError, ComputeSecretError) as exc:
            code = getattr(exc, "code", "credential_unavailable")
            return (
                "The provider lists a server taken as deleted, and did not delete it again: "
                f"{code}."
            ), True
        if receipt.observation is not None and receipt.observation.state == "terminated":
            await self._learned(operation, {**entry, "closed": True})
        return "The provider still listed a server taken as deleted. It was deleted again.", False

    async def _learned(
        self, operation: dict[str, Any], entry: dict[str, Any], step: str = "looking_for_gone"
    ) -> None:
        """Save what is known now about one server."""
        earlier = (operation.get("result") or {}).get(TAKEN_AS_GONE) or []
        entry = {**entry, "at": _now().isoformat()}
        await self.steps.checkpoint(operation, step, {TAKEN_AS_GONE: [*earlier, entry]})


def _created_here(acquired: dict[str, Any]) -> bool:
    """Whether the acquisition's own create named its resource.

    An administrator who resolves an unknown acquisition may have mistyped the identity. A 404 for
    it says nothing about the server that was created.
    """
    return not acquired.get("resolved_external_id")


def _belongs_to(allocation: dict[str, Any], ref: ResourceRef) -> bool:
    """Whether the record uses this very resource, as after an administrator resolved it so."""
    return allocation.get("external_id") == ref.external_id and allocation.get(
        "observed_state"
    ) not in {"terminated", "absent"}

"""Ask a provider for a server's next lease end, and ask again when a request is refused.

A renewal has one fixed target, so that a repeated request never adds time twice. One that ends
``blocked`` is followed by another after ``_ASK_AGAIN``, then twice as long each time up to
``_ASK_AGAIN_CAP``, but never longer than half the time left, until the lease ends. One whose
provider keeps answering that it cannot say now stays the same operation, which tries on by
itself. Either way one alert is sent for the lease end.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_clock import moment
from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.compute import ExtendComputeRequest, RenewalPolicy

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from cloud_agent.application.compute_resources import ComputeCommands
    from cloud_agent.application.compute_steps import OperationSteps

logger = get_logger(__name__)

_ACTOR = "compute-renewal"
_ASK_AGAIN = timedelta(minutes=5)
_ASK_AGAIN_CAP = timedelta(hours=1)
#: How long a renewal may go without an answer before it is reported.
_UNANSWERED = timedelta(minutes=15)
_REFUSED = frozenset({"blocked", "failed"})
_OPEN = frozenset({"pending", "running", "waiting", "unknown"})


def _of_lease(allocation_id: str, expires: datetime) -> str:
    """What the request IDs of every renewal of this lease end begin with."""
    return f"renew:{allocation_id}:{int(expires.timestamp())}:"


def next_request(
    row: dict[str, Any], operations: Sequence[dict[str, Any]], now: datetime, expires: datetime
) -> str | None:
    """The ID of the renewal to ask for now; None while one is open, or was refused just now."""
    first = f"{_of_lease(row['id'], expires)}{row['revision']}"
    asked = [
        op
        for op in operations
        if op["request_id"] == first or str(op["request_id"]).startswith(first + ":")
    ]
    if not asked:
        return first
    if any(op["state"] not in _REFUSED for op in asked):
        return None
    if now >= expires:
        return None
    refused_at = max(moment(op.get("updated_at")) or now for op in asked)
    wait = min(
        _ASK_AGAIN * 2 ** min(len(asked) - 1, 8),
        _ASK_AGAIN_CAP,
        # So that the last one is asked for within ``_ASK_AGAIN`` of the end.
        max(_ASK_AGAIN, (expires - refused_at) / 2),
    )
    return f"{first}:{len(asked) + 1}" if now - refused_at >= wait else None


def not_needed(
    operation: dict[str, Any],
    allocation: dict[str, Any],
    observed_end: datetime | None,
    now: datetime,
) -> str | None:
    """Why a renewal that has not been sent must not be sent any more, if there is a reason.

    It may have waited behind other work, or follow a request whose answer was lost. The policy
    may have changed since, or the lease may end later by now.
    """
    if operation.get("requested_by") != _ACTOR:
        return None
    asked_for = str(operation["request_id"]).removeprefix(f"renew:{allocation['id']}:")
    end = asked_for.partition(":")[0]
    if observed_end is not None and end.isdigit() and int(observed_end.timestamp()) > int(end):
        return "The lease already ends later than when this renewal was asked for."
    policy = RenewalPolicy.model_validate(allocation.get("policy") or {})
    if not policy.enabled:
        return "Automatic renewal was turned off before this renewal was sent."
    target = moment(operation["parameters"]["target_expires_at"])
    if target is not None and target > now + timedelta(seconds=policy.extend_to_horizon_seconds):
        return "The renewal policy no longer allows an extension this long."
    return None


def _failing(asked: Sequence[dict[str, Any]], now: datetime) -> str | None:
    """What to report of the renewals asked for one lease end, if they need attention."""
    refused = [op for op in asked if op["state"] in _REFUSED]
    # Later ones follow a refusal that was reported when it was new, also by a control plane that
    # has restarted since.
    first = min((moment(op.get("updated_at")) or now for op in refused), default=now)
    if refused and (len(refused) == 1 or now - first <= _UNANSWERED):
        code = _reason(refused[-1])
        # An internal error has already sent this alert, when it stopped the operation.
        return None if code == "internal_error" else f"extend stopped: {code}"
    for op in asked:
        since = moment(op.get("created_at"))
        if not refused and op["state"] in _OPEN and since and now - since >= _UNANSWERED:
            return f"extend waits: {_reason(op)}"
    return None


def _reason(operation: dict[str, Any]) -> str:
    reasons = (operation.get("result") or {}).get("blocked_reasons") or []
    return str(reasons[0].get("code")) if reasons else str(operation.get("step"))


class ComputeRenewal:
    """Submits the renewals that are due, and alerts once for each lease that is not extended."""

    def __init__(self, commands: ComputeCommands, steps: OperationSteps) -> None:
        self.commands = commands
        self.steps = steps
        # In memory, so a restart may repeat the alert while it is new or still unanswered.
        self._reported: set[str] = set()

    async def report_failing(
        self,
        row: dict[str, Any],
        operations: Sequence[dict[str, Any]],
        now: datetime,
        expires: datetime,
    ) -> None:
        """Alert when a renewal of this lease end was refused, or stays without an answer."""
        lease = _of_lease(row["id"], expires)
        if lease in self._reported:
            return
        asked = [op for op in operations if str(op["request_id"]).startswith(lease)]
        reason = _failing(asked, now)
        if reason is not None:
            self._reported.add(lease)
            await self.steps.notify("compute_operation_failing", row, reason)

    async def ask(
        self,
        row: dict[str, Any],
        policy: RenewalPolicy,
        operations: Sequence[dict[str, Any]],
        now: datetime,
        expires: datetime,
    ) -> None:
        """Queue the renewal that is due, if one is."""
        request_id = next_request(row, operations, now, expires)
        if request_id is None:
            return
        request = ExtendComputeRequest(
            request_id=request_id,
            # Whole seconds: some providers report expirations only to the second.
            target_expires_at=(now + timedelta(seconds=policy.extend_to_horizon_seconds)).replace(
                microsecond=0
            ),
            reason=policy.reason,
        )
        try:
            await self.commands.extend(row["id"], request, actor=_ACTOR)
        except (ComputeRefusal, ValueError):
            # Concurrent schedulers may have already persisted a fixed target.
            logger.warning("compute_renewal_not_submitted", extra={"allocation_id": row["id"]})

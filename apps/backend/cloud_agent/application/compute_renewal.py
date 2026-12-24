"""Ask a provider for a server's next lease end, and ask again when a request is refused.

A renewal has one fixed target, so that a repeated request never adds time twice. One that ends
``blocked`` is followed by another after ``_ASK_AGAIN``, then twice as long each time up to
``_ASK_AGAIN_CAP``, until the lease ends or its policy changes. The first refusal alerts.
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
_REFUSED = frozenset({"blocked", "failed"})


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
    refused_at = max((moment(op.get("updated_at")) or now for op in asked), default=now)
    wait = min(_ASK_AGAIN * 2 ** min(len(asked) - 1, 8), _ASK_AGAIN_CAP)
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


class ComputeRenewal:
    """Submits the renewals that are due, and alerts once for each lease that is not extended."""

    def __init__(self, commands: ComputeCommands, steps: OperationSteps) -> None:
        self.commands = commands
        self.steps = steps
        # In memory: the first refusal is followed by a second request within minutes, and then
        # no longer reported. A restart in between may repeat the alert.
        self._reported: set[str] = set()

    async def report_refused(
        self, row: dict[str, Any], operations: Sequence[dict[str, Any]], expires: datetime
    ) -> None:
        """Alert when the first renewal of this lease end was refused."""
        prefix = _of_lease(row["id"], expires)
        asked = [op for op in operations if str(op["request_id"]).startswith(prefix)]
        if len(asked) != 1 or asked[0]["state"] not in _REFUSED or prefix in self._reported:
            return
        self._reported.add(prefix)
        reasons = (asked[0].get("result") or {}).get("blocked_reasons") or []
        code = str(reasons[0].get("code")) if reasons else str(asked[0].get("step"))
        # An internal error has already sent this alert, when it stopped the operation.
        if code != "internal_error":
            await self.steps.notify("compute_operation_failing", row, f"extend stopped: {code}")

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

"""Ask a provider for a server's next lease end, and ask again when a request is refused.

A renewal has one fixed target, so that a repeated request never adds time twice. One that ends
``blocked`` is followed by another after ``_ASK_AGAIN``, then twice as long each time up to
``_ASK_AGAIN_CAP``, but never longer than half the time left, until the lease ends. One whose
provider keeps answering that it cannot say now stays the same operation, which tries on by
itself. Either way one alert is sent for the lease end, and another shortly before it. Nothing is
asked for while the account of the server needs its token entered again, and an alert says so once.
"""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import moment
from cloud_agent.application.compute.compute_steps import server_name
from cloud_agent.domain.compute import (
    CONNECTION_NEEDS_TOKEN,
    CONNECTION_REJECTED,
    MOVE_OUT_RENEWAL_LEAD_SECONDS,
    ComputeRefusal,
    move_out_window_seconds,
)
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.logging_utils import get_logger
from cloud_agent.providers.alert_webhook import webhook_saved
from cloud_agent.schemas.compute import ExtendComputeRequest

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from cloud_agent.application.compute.compute_resources import ComputeCommands
    from cloud_agent.application.compute.compute_steps import OperationSteps
    from cloud_agent.ports.external.compute_provider import ResourceObservation

logger = get_logger("cloud_agent.application.compute_renewal")

_ACTOR = "compute-renewal"
_ASK_AGAIN = timedelta(minutes=5)
_ASK_AGAIN_CAP = timedelta(hours=1)
#: How long a renewal may go without an answer before it is reported; at most half the time left.
_UNANSWERED = timedelta(minutes=15)
#: How long any request may take, also one made close to the end or after it.
_ANSWER = timedelta(minutes=1)
#: How long a request whose answer was lost keeps other work of its server waiting.
CONFIRMATION = timedelta(minutes=10)
#: How long before the end a lease that is still not extended is reported once more.
_ENDING = timedelta(minutes=30)
#: The least wait between two tries of an open renewal near the end.
_LEAST_WAIT = timedelta(seconds=30)
_REFUSED = frozenset({"blocked", "failed"})
_OPEN = frozenset({"pending", "running", "waiting", "unknown"})


def renewal_window(policy: RenewalPolicy) -> timedelta:
    """How long before its end a lease is renewed.

    An extension is granted or given up before the move-out window opens, so a granted one keeps
    the groups where they are.
    """
    move_out = move_out_window_seconds(policy.model_dump())
    return timedelta(
        seconds=max(
            policy.renew_before_seconds,
            move_out + MOVE_OUT_RENEWAL_LEAD_SECONDS if move_out else 0,
        )
    )


def retry_before_end(delay: float, allocation: dict[str, Any] | None, now: datetime) -> float:
    """The wait before an open renewal's next try: at most half the time the lease has left."""
    expires = moment((allocation or {}).get("expires_at"))
    if expires is None or expires <= now:
        return delay
    return min(delay, max(_LEAST_WAIT, (expires - now) / 2).total_seconds())


def repeats_now(asked: dict[str, Any], observation: ResourceObservation, now: datetime) -> bool:
    """Whether to send an extension again whose answer was lost, after a read without its effect.

    Only close to the end, where ``CONFIRMATION`` would leave no time to ask again: after half the
    time that was left. The target is absolute, so both requests ask for the same end.
    """
    requested = moment(asked.get("extension_requested_at"))
    end = moment(asked.get("extension_initial_expires_at"))
    if (
        requested is None
        or end is None
        or observation.expires_at != end
        or now >= end
        or asked.get("extension_response_received")
    ):
        return False
    wait = max(_LEAST_WAIT, (end - requested) / 2)
    return wait < CONFIRMATION and now - requested >= wait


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


def _unanswered(op: dict[str, Any], now: datetime, expires: datetime) -> bool:
    """Whether this renewal is open for longer than an answer may take."""
    since = moment(op.get("created_at"))
    return (
        op["state"] in _OPEN
        and since is not None
        and now - since >= max(_ANSWER, min(_UNANSWERED, (expires - since) / 2))
    )


def _failing(asked: Sequence[dict[str, Any]], now: datetime, expires: datetime) -> str | None:
    """What to report of the renewals asked for one lease end, if they need attention."""
    refused = [op for op in asked if op["state"] in _REFUSED]
    # Later ones follow a refusal that was reported when it was new, also by a control plane that
    # has restarted since.
    first = min((moment(op.get("updated_at")) or now for op in refused), default=now)
    if refused and (len(refused) == 1 or now - first <= _UNANSWERED):
        code = _reason(refused[-1])
        # An internal error has already sent this alert, when it stopped the operation.
        return None if code == "internal_error" else f"extend stopped: {code}"
    waiting = [op for op in asked if _unanswered(op, now, expires)]
    return f"extend waits: {_reason(waiting[0])}" if waiting and not refused else None


def _trouble(
    row: dict[str, Any], asked: Sequence[dict[str, Any]], now: datetime, expires: datetime
) -> str | None:
    """Why this lease may not be extended, if its renewal is in trouble.

    A provider that refuses the account is trouble too, although nothing is asked for then.
    """
    if row.get("connection_status") == CONNECTION_REJECTED:
        return "the provider refuses the credential of this server's account"
    if row.get("connection_status") == CONNECTION_NEEDS_TOKEN:
        return "the token of this server's account is needed again for the present API address"
    for op in asked:
        if op["state"] in _REFUSED or _unanswered(op, now, expires):
            return _reason(op)
    return None


def _reason(operation: dict[str, Any]) -> str:
    reasons = (operation.get("result") or {}).get("blocked_reasons") or []
    return str(reasons[0].get("code")) if reasons else str(operation.get("step"))


def _waits_for_token(row: dict[str, Any], now: datetime) -> bool:
    """Whether the lease would be renewed if the token of the server's account was not needed."""
    end = moment(row.get("expires_at"))
    return (
        row.get("connection_status") == CONNECTION_NEEDS_TOKEN
        and row["management_mode"] == "manage"
        and bool((row.get("policy") or {}).get("enabled"))
        and not row.get("release_committed_at")
        and end is not None
        and end > now
    )


class ComputeRenewal:
    """Submits the renewals that are due, and alerts for each lease that is not extended."""

    def __init__(self, commands: ComputeCommands, steps: OperationSteps) -> None:
        self.commands = commands
        self.steps = steps
        # In memory, so a restart may repeat the alert while it is new or still unanswered.
        self._reported: set[str] = set()
        self._ending_reported: set[str] = set()
        self._accounts_logged: set[tuple[str, str]] = set()

    async def report(
        self,
        row: dict[str, Any],
        policy: RenewalPolicy,
        operations: Sequence[dict[str, Any]],
        now: datetime,
        expires: datetime,
        *,
        replaced: bool,
    ) -> None:
        """Alert when a renewal of this lease end is in trouble, and once more shortly before it.

        ``replaced`` says that another server takes this one's place in time.
        """
        lease = _of_lease(row["id"], expires)
        asked = [op for op in operations if str(op["request_id"]).startswith(lease)]
        ending = timedelta(0) < expires - now <= min(_ENDING, renewal_window(policy) / 2)
        cause = _trouble(row, asked, now, expires)
        if ending and cause and not replaced and row["management_mode"] == "manage":
            if lease not in self._ending_reported:
                self._ending_reported.add(lease)
                # Says all that the first one would.
                self._reported.add(lease)
                await self.steps.notify(
                    "compute_operation_failing",
                    row,
                    f"extend has not succeeded: {cause}. The lease ends at "
                    f"{expires.astimezone(UTC):%Y-%m-%d %H:%M} UTC. Unless it is extended first, "
                    "the server and everything that is only on it will be gone then",
                )
            return
        if lease in self._reported:
            return
        reason = _failing(asked, now, expires)
        if reason is not None:
            self._reported.add(lease)
            await self.steps.notify("compute_operation_failing", row, reason)

    async def report_accounts(self, rows: Sequence[dict[str, Any]], now: datetime) -> None:
        """Alert once for each account that needs its token while leases are to be renewed with it.

        Nothing is asked of the provider meanwhile, so no renewal would stop and say so. An alert
        that nobody received is sent again at the next pass.
        """
        leases: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if _waits_for_token(row, now):
                leases.setdefault(row["connection_id"], []).append(row)
        for account in await self.steps.repository.accounts_to_report(leases.keys()):
            logged = (account["id"], account["address"])
            if logged in self._accounts_logged and not webhook_saved():
                continue
            self._accounts_logged.add(logged)
            first, *others = sorted(
                leases[account["id"]], key=lambda row: moment(row["expires_at"]) or now
            )
            ends = moment(first["expires_at"]) or now
            also = ", ".join(map(server_name, others))
            delivered = await self.steps.notify(
                "compute_operation_failing",
                first,
                f"extend is not asked for: the account {account['name']} needs its token again for "
                "the present API address. Enter it under Settings, Servers, Cloud accounts. The "
                f"lease ends at {ends.astimezone(UTC):%Y-%m-%d %H:%M} UTC. Unless it is extended "
                f"first, the server and everything that is only on it will be gone then"
                + (f". Not renewed either: {also}" if also else ""),
            )
            if delivered:
                # Last, so that a crash repeats the alert and never loses it.
                await self.steps.repository.account_reported(
                    connection_id=account["id"], address=account["address"]
                )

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

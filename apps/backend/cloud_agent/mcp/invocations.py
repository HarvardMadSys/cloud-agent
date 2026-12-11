"""The lifecycle of a call that needed a decision, and its timeout contract.

A held call is the one place in this feature where the platform stops and waits
for a person, which means it is the one place where a timeout can be wrong in a
way nobody notices. Four clocks run at once -- how long the owner is given to
decide, how long the CLI will wait for a tool result, how long the relay will
hold a request, and when the job's lease expires -- and a platform that applies
its own clock alone ends up either abandoning approvals the owner was still
considering or holding a lease open for a job that is already gone.

The contract is therefore one value: :func:`deadline_for` returns the earliest
instant any layer is willing to wait until, and everything else derives from
it. Waiting never holds a database transaction, and the job keeps its normal
lease while it waits, so a job waiting on its owner is not distinguishable from
a job doing anything else.

A decision that arrives late is not a decision, and dispatch is never
retried blindly: the store's fenced writes enforce both
(:mod:`cloud_agent.storage.repositories.mcp.invocations`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from cloud_agent.mcp.models import Invocation, InvocationStatus

#: How long an owner is given to answer, when nothing tighter applies.
DEFAULT_DECISION_WINDOW = timedelta(minutes=10)

#: The largest stored argument body a held call may carry, in encoded bytes.
#: A held call keeps its arguments, encrypted, in a table every tenant shares
#: until its owner decides, so that the owner can see what they are approving.
#: A body past this is not something a person reviews, and it is refused
#: rather than stored.
MAX_HELD_ARGUMENTS_BYTES = 256 * 1024


@dataclass(frozen=True)
class Deadline:
    """The earliest instant any layer is willing to wait until, and which one."""

    expires_at: datetime
    source: str

    def remaining(self, *, now: datetime | None = None) -> timedelta:
        """How long is left, never negative."""
        current = now or datetime.now(UTC)
        return max(self.expires_at - current, timedelta(0))

    @property
    def passed(self) -> bool:
        """Whether the deadline is already behind us."""
        return self.remaining() == timedelta(0)


def deadline_for(
    *,
    created_at: datetime,
    decision_window: timedelta = DEFAULT_DECISION_WINDOW,
    cli_timeout: timedelta | None = None,
    relay_timeout: timedelta | None = None,
    runner_deadline: datetime | None = None,
    lease_expires_at: datetime | None = None,
) -> Deadline:
    """The earliest deadline among every layer that is waiting.

    Each layer is optional because each is absent in some configuration -- a
    job with no lease deadline, a runtime that reports no tool timeout -- and an
    absent layer must not become an infinite one by accident. Only the decision
    window is required, so there is always an answer.
    """
    candidates: list[tuple[datetime, str]] = [
        (_ensure_aware(created_at) + decision_window, "decision_window")
    ]
    if cli_timeout is not None:
        candidates.append((_ensure_aware(created_at) + cli_timeout, "cli_timeout"))
    if relay_timeout is not None:
        candidates.append((_ensure_aware(created_at) + relay_timeout, "relay_timeout"))
    if runner_deadline is not None:
        candidates.append((_ensure_aware(runner_deadline), "runner_deadline"))
    if lease_expires_at is not None:
        candidates.append((_ensure_aware(lease_expires_at), "lease"))
    expires_at, source = min(candidates, key=lambda item: item[0])
    return Deadline(expires_at=expires_at, source=source)


def _ensure_aware(value: datetime) -> datetime:
    """Read a naive timestamp as UTC, matching how the store writes them."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


RECOVERY_GUIDANCE = (
    "This call was sent but the result could not be confirmed, so it will not be retried. "
    "Check the service directly before asking the agent to try again."
)


def recovery_note(invocation: Invocation) -> str:
    """What the interface tells the owner about an unconfirmable call."""
    if invocation.status is InvocationStatus.OUTCOME_UNKNOWN:
        return RECOVERY_GUIDANCE
    if invocation.status is InvocationStatus.EXPIRED:
        return "This approval expired before it was used. Ask the agent again to re-request it."
    if invocation.status is InvocationStatus.DENIED:
        return "This call was denied."
    return ""


__all__ = [
    "DEFAULT_DECISION_WINDOW",
    "MAX_HELD_ARGUMENTS_BYTES",
    "RECOVERY_GUIDANCE",
    "Deadline",
    "deadline_for",
    "recovery_note",
]

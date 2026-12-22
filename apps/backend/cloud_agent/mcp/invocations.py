"""The bounds of a call held for a decision, and what its owner is told once it ends."""

from __future__ import annotations

from datetime import timedelta

from cloud_agent.mcp.models import Invocation, InvocationStatus

#: How long an owner is given to answer.
DEFAULT_DECISION_WINDOW = timedelta(minutes=10)

#: The largest argument body a held call may keep, in encoded bytes, for its owner to review.
MAX_HELD_ARGUMENTS_BYTES = 256 * 1024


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

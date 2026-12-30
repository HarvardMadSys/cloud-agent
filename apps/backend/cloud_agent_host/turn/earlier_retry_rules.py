"""When a turn that could not start is tried again, for a control plane of the release before.

That one leaves the decision to the host, and sends what it needs with the claim. The rules are
those of ``cloud_agent.domain.turn_endings``, which a test compares.
"""

# COMPAT(remove-after=2027-01-13): every control plane answers ``ControlPlane.start_failed``.
# ``unserved_attempts`` and ``unserved_s`` of the claimed job and the wait that a release asks for
# go with this module.

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_shared.shared_protocol import (
    CONTROL_PLANE_UNAVAILABLE,
    SANDBOX_MANAGER_UNAVAILABLE,
    SANDBOX_OUT_OF_PROCESSES,
    SANDBOX_STOPPED,
    SNAPSHOT_LOAD_UNANSWERED,
)

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob

#: The attempt that fails a turn handed back for one of these reasons. Those whose sandbox manager
#: was away do not count.
LAST_UNANSWERED_ATTEMPT = 3
LAST_FULL_SANDBOX_ATTEMPT = LAST_UNANSWERED_ATTEMPT + 2
#: How long after its first hand-back for an absent sandbox manager a turn may still go back.
UNSERVED_LIMIT_S = 900.0
_UNSERVED_WAIT_S, _LONGEST_UNSERVED_WAIT_S = 30.0, 240.0
_LAST_ATTEMPT = {
    CONTROL_PLANE_UNAVAILABLE: LAST_UNANSWERED_ATTEMPT,
    SNAPSHOT_LOAD_UNANSWERED: LAST_UNANSWERED_ATTEMPT,
    SANDBOX_OUT_OF_PROCESSES: LAST_FULL_SANDBOX_ATTEMPT,
    SANDBOX_STOPPED: LAST_UNANSWERED_ATTEMPT,
}


def goes_back(reason: str, job: ClaimedJob) -> bool:
    """Whether the turn goes back to the queue, rather than fail."""
    if reason == SANDBOX_MANAGER_UNAVAILABLE:
        return job.unserved_s < UNSERVED_LIMIT_S
    last = _LAST_ATTEMPT.get(reason)
    return last is None or job.attempt_no - job.unserved_attempts < last


def wait_s(reason: str, job: ClaimedJob) -> float | None:
    """How long no host may claim it then, in seconds. ``None``: the control plane's own wait."""
    if reason != SANDBOX_MANAGER_UNAVAILABLE:
        return None
    return min(_UNSERVED_WAIT_S * 2 ** min(job.unserved_attempts, 8), _LONGEST_UNSERVED_WAIT_S)

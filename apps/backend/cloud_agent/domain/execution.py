"""Job, attempt and event lifecycle values."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class JobStreamState:
    """The current turn state and pull-request URL an event stream needs."""

    state: str
    published_pr_url: str | None


# ``cancel_requested`` is a flag beside ``state``: the heartbeat response delivers it, and the
# worker makes the fenced transition to ``cancelled``.
QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
TERMINAL_STATES = (SUCCEEDED, FAILED, CANCELLED)

#: The state a new turn is created in; a Fork's copies start in their source turns' terminal states.
INITIAL_STATE = QUEUED

#: The states the store's writes can move a turn to. ``test_job_state_transitions.py`` requires it
#: to be exactly what the SQL statements can do.
JOB_STATE_TRANSITIONS: Mapping[str, frozenset[str]] = {
    QUEUED: frozenset({RUNNING, FAILED, CANCELLED}),
    RUNNING: frozenset({QUEUED, SUCCEEDED, FAILED, CANCELLED}),
    SUCCEEDED: frozenset(),
    FAILED: frozenset(),
    CANCELLED: frozenset(),
}


# Control events of attempts the platform ended.
EVENT_ATTEMPT_SUPERSEDED = "attempt_superseded"
EVENT_ATTEMPT_ABORTED = "attempt_aborted"

# The platform gave up before the agent started, so it does not count toward the retry budget.
ATTEMPT_ABORTED = "aborted"

"""What a failed attempt at an administrator's sandbox deletion leads to."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from cloud_agent.domain.backoff import doubling_backoff

#: Automatic attempts one deletion request may spend before an administrator
#: has to resume it.
DELETION_RETRY_MAX_ATTEMPTS = 8
#: How long after the first attempt at a request, or at its resumption, automatic retries continue.
DELETION_RETRY_WINDOW_SECONDS = 24 * 60 * 60
#: The first retry's delay, doubled for every attempt after it, up to the cap.
DELETION_RETRY_BASE_SECONDS = 60
DELETION_RETRY_MAX_SECONDS = 60 * 60
#: How long the sweep of deleted chats waits before it asks a host again whose disk was too full,
#: doubled for each request that failed: an hour after the first.
FULL_DISK_RETRY_SECONDS = 30 * 60

#: How long a sandbox that never recorded a container stays unchanged before the sweep of deleted
#: chats deletes it.
NEVER_CREATED_QUIET_SECONDS = 15 * 60
#: The longest the sweep of deleted chats waits before it asks a host again that refused.
SWEEP_MAX_WAIT_SECONDS = 24 * 60 * 60

#: Any other class is treated as needing an administrator.
RETRY_CLASSES = frozenset({"transient", "permanent", "operator_action"})

_TERMINAL_REASONS = {
    "permanent": "permanent_failure",
    "operator_action": "operator_action_required",
    "transient": "retry_not_retained",
}


@dataclass(frozen=True, slots=True)
class DeletionFailure:
    """A fenced deletion request's state and the failure reported against it."""

    #: ``pending`` or ``archived``: the request's deletion state when it failed.
    deletion_state: str
    #: Attempts the request has spent, the one that failed included.
    retry_count: int
    #: Whether the request's retry window is still open, by the database clock.
    window_open: bool
    #: Whether the worker asks for a pending request to stay pending.
    retain_pending: bool
    retry_class: str | None
    error: str


@dataclass(frozen=True, slots=True)
class DeletionDecision:
    """What the store writes for one recorded failure."""

    #: The reported class, or ``operator_action`` for one this does not know.
    retry_class: str
    retry_scheduled: bool
    #: Automatic retries were allowed but the budget or window ran out.
    retry_exhausted: bool
    #: The request keeps its state, and stops retrying until resumed.
    retry_stopped: bool
    #: Seconds until the scheduled retry; ``None`` when none is scheduled.
    delay_seconds: float | None
    error: str
    #: Why automatic handling ended, or ``None`` while a retry is scheduled.
    terminal_reason: str | None


def _retry_delay_seconds(retry_count: int) -> float:
    return doubling_backoff(DELETION_RETRY_BASE_SECONDS, DELETION_RETRY_MAX_SECONDS, retry_count)


def is_last_deletion_attempt(
    *, retry_count: int, retry_started_at: datetime, now: datetime
) -> bool:
    """Whether an attempt that fails ``now`` is the last automatic one its request gets."""
    next_at = now + timedelta(seconds=_retry_delay_seconds(retry_count))
    return retry_count >= DELETION_RETRY_MAX_ATTEMPTS or next_at >= retry_started_at + timedelta(
        seconds=DELETION_RETRY_WINDOW_SECONDS
    )


def decide_deletion_failure(failure: DeletionFailure) -> DeletionDecision:
    """Decide whether a failed deletion is retried, and what is recorded.

    An archived request, or a pending one the worker asks to keep, is retried when its failure is
    ``transient`` and the budget and window allow; otherwise it stops until an administrator resumes
    it. Any other request becomes ``failed``.
    """
    retry_requested = failure.deletion_state == "archived" or failure.retain_pending
    retry_class = failure.retry_class if failure.retry_class in RETRY_CLASSES else "operator_action"
    automatic_retry_allowed = retry_class == "transient"
    retry_scheduled = (
        retry_requested
        and automatic_retry_allowed
        and failure.retry_count < DELETION_RETRY_MAX_ATTEMPTS
        and failure.window_open
    )
    retry_exhausted = retry_requested and automatic_retry_allowed and not retry_scheduled
    retry_stopped = retry_requested and not retry_scheduled
    error = failure.error
    delay_seconds: float | None = None
    if retry_scheduled:
        delay_seconds = _retry_delay_seconds(failure.retry_count)
        final_error = error[:400]
    elif retry_exhausted:
        final_error = (
            error[:300] + " Automatic deletion retry budget exhausted; an administrator can resume "
            "this request."
        )
    elif retry_stopped:
        final_error = (
            error[:300]
            + " Automatic retries stopped for this failure; an administrator can resume "
            "this request after resolving it."
        )
    else:
        final_error = error[:500]
    terminal_reason = None
    if retry_exhausted:
        terminal_reason = "retry_budget_exhausted"
    elif not retry_scheduled:
        terminal_reason = _TERMINAL_REASONS[retry_class]
    return DeletionDecision(
        retry_class=retry_class,
        retry_scheduled=retry_scheduled,
        retry_exhausted=retry_exhausted,
        retry_stopped=retry_stopped,
        delay_seconds=delay_seconds,
        error=final_error,
        terminal_reason=terminal_reason,
    )


@dataclass(frozen=True, slots=True)
class DeletionFailureDecision:
    """Database-authoritative result of a fenced deletion failure transition."""

    recorded: bool
    retry_scheduled: bool
    retry_at: datetime | None
    terminal_reason: str | None

    def __bool__(self) -> bool:
        """Keep existing truth tests aligned with whether the fence was recorded."""
        return self.recorded

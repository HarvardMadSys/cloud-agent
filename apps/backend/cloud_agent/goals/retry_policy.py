"""Scheduling retry limits and delay for a conversation's goal, from the live settings."""

from __future__ import annotations

from cloud_agent.domain.backoff import doubling_backoff
from cloud_agent.settings import integer_setting, number_setting


def wakeup_backoff(attempts: int) -> float:
    """How long to wait before trying a failed wakeup again."""
    return doubling_backoff(
        number_setting("goals.wakeup_backoff_seconds"),
        number_setting("goals.wakeup_backoff_max_seconds"),
        attempts,
    )


def capped_backoff(seconds: float) -> float:
    """``seconds``, but no longer than the longest backoff a wakeup waits."""
    return min(seconds, number_setting("goals.wakeup_backoff_max_seconds"))


def is_exhausted(attempts: int) -> bool:
    """Whether a wakeup has failed often enough to stop retrying it."""
    return attempts >= integer_setting("goals.max_wakeup_attempts")

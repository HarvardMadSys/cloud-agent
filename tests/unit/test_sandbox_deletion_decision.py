"""A failed sandbox deletion's retry decision, made without a database.

``fail_admin_sandbox_deletion`` locks the request, reads it and writes what
:func:`decide_deletion_failure` decides. The end-to-end behaviour is covered
by ``tests/integration/storage/test_admin_sandbox_deletion.py``; this pins the
decision's own branches.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from cloud_agent.domain.sandbox_deletion import (
    DELETION_RETRY_MAX_ATTEMPTS,
    DELETION_RETRY_MAX_SECONDS,
    DELETION_RETRY_WINDOW_SECONDS,
    DeletionFailure,
    decide_deletion_failure,
    is_last_deletion_attempt,
)


def _failure(**overrides: object) -> DeletionFailure:
    values: dict[str, object] = {
        "deletion_state": "archived",
        "retry_count": 1,
        "window_open": True,
        "retain_pending": False,
        "retry_class": "transient",
        "error": "upload timed out",
    }
    values.update(overrides)
    return DeletionFailure(**values)  # type: ignore[arg-type]


def test_a_transient_failure_of_an_archived_request_is_retried_with_backoff() -> None:
    first = decide_deletion_failure(_failure(retry_count=1))
    third = decide_deletion_failure(_failure(retry_count=3))
    assert (first.retry_scheduled, first.delay_seconds, first.terminal_reason) == (True, 60, None)
    assert third.delay_seconds == 240
    assert first.error == "upload timed out"


def test_each_failure_doubles_the_wait_up_to_an_hour() -> None:
    waits = [
        decide_deletion_failure(_failure(retry_count=spent)).delay_seconds
        for spent in range(1, DELETION_RETRY_MAX_ATTEMPTS + 1)
    ]
    assert waits == [60, 120, 240, 480, 960, 1920, DELETION_RETRY_MAX_SECONDS, None]
    assert DELETION_RETRY_MAX_SECONDS == 3600


@pytest.mark.parametrize(
    "overrides",
    [{"retry_count": DELETION_RETRY_MAX_ATTEMPTS}, {"window_open": False}],
)
def test_a_spent_budget_or_closed_window_stops_retries(overrides: dict[str, object]) -> None:
    decision = decide_deletion_failure(_failure(**overrides))
    assert not decision.retry_scheduled
    assert decision.retry_exhausted and decision.retry_stopped
    assert decision.terminal_reason == "retry_budget_exhausted"
    assert decision.error.endswith("an administrator can resume this request.")


def test_an_unknown_retry_class_needs_an_administrator() -> None:
    decision = decide_deletion_failure(_failure(retry_class="mystery"))
    assert decision.retry_class == "operator_action"
    assert decision.retry_stopped and not decision.retry_exhausted
    assert decision.terminal_reason == "operator_action_required"
    assert "after resolving it" in decision.error


def test_a_pending_request_not_kept_fails() -> None:
    decision = decide_deletion_failure(
        _failure(deletion_state="pending", retry_class="permanent", error="x" * 600)
    )
    assert not (decision.retry_scheduled or decision.retry_stopped or decision.retry_exhausted)
    assert decision.terminal_reason == "permanent_failure"
    assert decision.error == "x" * 500


def test_a_pending_request_kept_retries_like_an_archived_one() -> None:
    decision = decide_deletion_failure(_failure(deletion_state="pending", retain_pending=True))
    assert decision.retry_scheduled


@pytest.mark.parametrize(
    ("retry_count", "seconds_left", "last"),
    [
        (1, 61, False),
        (1, 60, True),
        (DELETION_RETRY_MAX_ATTEMPTS - 1, 3601, False),
        (DELETION_RETRY_MAX_ATTEMPTS - 1, 3600, True),
        (DELETION_RETRY_MAX_ATTEMPTS, DELETION_RETRY_WINDOW_SECONDS, True),
    ],
)
def test_the_last_attempt_is_the_one_no_retry_can_follow(
    retry_count: int, seconds_left: int, last: bool
) -> None:
    """A retry due after the window is never claimed."""
    now = datetime.now(UTC)
    started_at = now - timedelta(seconds=DELETION_RETRY_WINDOW_SECONDS - seconds_left)
    assert (
        is_last_deletion_attempt(retry_count=retry_count, retry_started_at=started_at, now=now)
        is last
    )

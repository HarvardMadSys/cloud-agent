"""The compute workflows' one clock, and how they read a stored time."""

from __future__ import annotations

from datetime import UTC, datetime

from cloud_agent.application import (
    compute_clock,
)


def test_the_clock_reads_utc() -> None:
    assert compute_clock.now().tzinfo is UTC


def test_a_stored_time_reads_as_a_datetime() -> None:
    at = datetime(2026, 12, 21, 12, tzinfo=UTC)
    assert compute_clock.moment(None) is None
    assert compute_clock.moment(at) is at
    assert compute_clock.moment("2026-12-21T12:00:00+00:00") == at

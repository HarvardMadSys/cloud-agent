"""The compute workflows' one clock, and how they read a stored time."""

from __future__ import annotations

from datetime import UTC, datetime

from cloud_agent.application import (
    compute_acquisition,
    compute_clock,
    compute_diagnostic_values,
    compute_reconcile,
    compute_rotation,
)


def test_the_clock_reads_utc() -> None:
    assert compute_clock.now().tzinfo is UTC


def test_a_stored_time_reads_as_a_datetime() -> None:
    at = datetime(2026, 12, 21, 12, tzinfo=UTC)
    assert compute_clock.moment(None) is None
    assert compute_clock.moment(at) is at
    assert compute_clock.moment("2026-12-21T12:00:00+00:00") == at


def test_each_workflow_binds_the_clock_under_its_own_name(monkeypatch) -> None:
    """A test moves one workflow's clock without moving the others."""
    for module in (compute_acquisition, compute_reconcile, compute_rotation):
        assert module._now is compute_clock.now
        assert module._moment is compute_clock.moment
    assert compute_diagnostic_values._now is compute_clock.now
    moved = datetime(2030, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(compute_reconcile, "_now", lambda: moved)
    assert compute_rotation._now() != moved

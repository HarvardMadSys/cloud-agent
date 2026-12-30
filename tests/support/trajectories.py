"""Attempts as the trajectory reads return them, for tests without a database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.attempt_totals import TOKEN_COUNTS, AttemptTotals
from cloud_agent.domain.trajectory import Attempt, AttemptTrajectory

if TYPE_CHECKING:
    from cloud_agent_shared.trajectory.spans import Span

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


def totals(**sums: Any) -> AttemptTotals:
    """The totals of an attempt that did nothing and counted no tokens, but for ``sums``."""
    nothing: dict[str, Any] = {
        "tool_calls": 0,
        "failed_tool_calls": 0,
        "untimed_tool_calls": 0,
        "tools_ms": 0,
        "tools_exact": False,
        "recorded_ms": 0,
        "first_output_at": None,
        **dict.fromkeys(TOKEN_COUNTS),
    }
    return AttemptTotals(**nothing | sums)


def attempt(**known: Any) -> Attempt:
    """An attempt that ran for a second from noon and has no spans, but for what is ``known``."""
    usual: dict[str, Any] = {
        "id": 100,
        "no": 1,
        "status": "finished",
        "continuity_mode": None,
        "context_status": "new",
        "started_at": NOON,
        "finished_at": NOON + timedelta(seconds=1),
        "whole": True,
        "totals": None,
    }
    return Attempt(**usual | known)


def trajectory_of(*spans: Span, cut: bool = False, **known: Any) -> AttemptTrajectory:
    """An :func:`attempt` with ``spans``."""
    return AttemptTrajectory(attempt=attempt(**known), spans=spans, cut=cut)

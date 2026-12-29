"""Attempts as the trajectory reads return them, for tests without a database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.trajectory import AttemptTime, AttemptTrajectory

if TYPE_CHECKING:
    from cloud_agent_shared.trajectory.spans import Span

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


def attempt(*spans: Span, cut: bool = False, **time: Any) -> AttemptTrajectory:
    """An attempt that ran for a second from noon with ``spans``, unless ``time`` says otherwise."""
    known: dict[str, Any] = {
        "id": 100,
        "no": 1,
        "status": "finished",
        "continuity_mode": None,
        "context_status": "new",
        "started_at": NOON,
        "finished_at": NOON + timedelta(seconds=1),
        "tools_ms": None,
        "tools_exact": False,
    }
    return AttemptTrajectory(time=AttemptTime(**known | time), spans=spans, cut=cut)

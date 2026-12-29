"""Attempts and spans as API models."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from cloud_agent.schemas.trajectory import SpanFacts, SpanView

if TYPE_CHECKING:
    from cloud_agent.domain.trajectory import Attempt, AttemptTrajectory


def timing_fields(attempt: Attempt) -> dict[str, Any]:
    """The fields of ``AgentTrajectoryAttemptTiming``."""
    return {
        "attempt_id": attempt.id,
        "attempt_no": attempt.no,
        "continuity_mode": attempt.continuity_mode,
        "context_status": attempt.context_status,
        "started_at": attempt.started_at.isoformat(),
        "duration_ms": attempt.duration_ms,
        "tool_time_ms": attempt.tools_ms,
        "tool_timing_exact": attempt.tools_exact,
    }


def trajectory_fields(trajectory: AttemptTrajectory) -> dict[str, Any]:
    """The fields of ``AgentAttemptTrajectory``."""
    spans = [
        SpanView(
            no=span.no,
            kind=span.kind,
            name=span.name,
            parent=span.parent,
            agent=span.agent,
            state=trajectory.standing(span),
            started_at=span.started_at,
            duration_ms=span.duration_ms,
            clock=span.clock,
            facts=cast(
                "SpanFacts",
                {name: held for name, held in span.facts.items() if name != "member_window"},
            ),
        )
        for span in trajectory.spans
    ]
    return timing_fields(trajectory.attempt) | {"spans": spans, "spans_cut": trajectory.cut}

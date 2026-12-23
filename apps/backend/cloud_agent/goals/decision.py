"""What happens after one turn, as one function with no I/O in it.

The order of the checks in :func:`_after_turn` is the specification. :func:`decide` asks it about
an active goal only, and lets nothing run after a turn the owner stopped.
"""

from __future__ import annotations

from dataclasses import dataclass

from cloud_agent.domain.goals import GoalAction, GoalPauseReason, GoalReport, GoalReportParse
from cloud_agent.goals.models import MAX_REASON_CHARS, GoalState


@dataclass(frozen=True)
class GoalContext:
    """Everything the decision depends on; the ``turn`` fields are of the turn just ended."""

    state: GoalState
    goal_id: str
    #: The owner's own bound; ``None`` is no limit, the ordinary case.
    max_rounds: int | None
    rounds_used: int
    turn_job_id: str | None = None
    turn_goal_id: str | None = None
    turn_state: str = "succeeded"
    #: The owner pressed Stop on it, which a turn that was finishing can outrun.
    turn_stopped: bool = False
    #: ``None`` when the turn was not an automatic round, or is not judged.
    report_parse: GoalReportParse | None = None
    report: GoalReport | None = None
    report_detail: str | None = None
    turn_detail: str | None = None
    #: A person has written since this turn was created.
    thread_has_newer_input: bool = False
    #: Whether this runtime's final message can carry a report.
    runtime_supported: bool = True


def decide(ctx: GoalContext) -> GoalAction:
    """The next thing to do about this conversation's goal."""
    if ctx.state != "active":
        return GoalAction(kind="none")
    action = _after_turn(ctx)
    # A stopped turn may still complete the goal, but nothing runs after it by itself.
    if ctx.turn_stopped and action.kind in ("none", "queue_work_round"):
        return _pause("cancelled")
    return action


def _after_turn(ctx: GoalContext) -> GoalAction:
    """What the turn that just ended asks for, for an active goal."""
    if ctx.turn_state == "failed":
        return _pause("execution_failed", ctx.turn_detail)
    if ctx.turn_state == "cancelled":
        return _pause("cancelled")
    # A round of a replaced objective cannot speak for this one.
    if ctx.turn_goal_id is not None and ctx.turn_goal_id != ctx.goal_id:
        return GoalAction(kind="none")
    if not ctx.runtime_supported:
        return _pause("runtime_unsupported")
    # Not the same fact as no report: the message was never complete.
    if ctx.report_parse == "unavailable":
        return _pause("report_unavailable", ctx.report_detail)
    if ctx.report_parse == "invalid":
        return _pause("report_invalid", f"the goal report could not be read ({ctx.report_detail})")
    if ctx.thread_has_newer_input:
        return GoalAction(kind="none")
    if ctx.report is not None:
        if ctx.report.outcome == "needs_input":
            return _pause("needs_input", ctx.report.reason)
        return GoalAction(kind="complete", completion_basis="model_reported")
    # After the report, so a completion on the last permitted round still counts.
    if ctx.max_rounds is not None and ctx.rounds_used >= ctx.max_rounds:
        return _pause(
            "round_limit",
            f"the goal reached the {ctx.max_rounds} automatic rounds you set "
            "for it; resume it to continue without that limit",
        )
    return GoalAction(kind="queue_work_round")


def _pause(reason: GoalPauseReason, message: str | None = None) -> GoalAction:
    return GoalAction(
        kind="pause", reason=reason, message=(message or "")[:MAX_REASON_CHARS] or None
    )


__all__ = ["GoalContext", "decide"]

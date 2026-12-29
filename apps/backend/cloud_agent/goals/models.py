"""A conversation's completion goal, and the bounds the platform enforces on it.

``revision`` moves on every accepted goal write and never resets; ``goal_id`` is
the identity of the objective, and replacing the objective mints a new one.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 - Pydantic model field.
from typing import Literal

from pydantic import BaseModel

from cloud_agent.domain.errors import Refused
from cloud_agent.domain.goals import GoalPauseReason  # noqa: TC001 - Pydantic model field.
from cloud_agent_shared.runtime_catalog import runtimes_with

#: Carried verbatim in every turn's prompt.
MAX_OBJECTIVE_CHARS = 4000
MAX_REASON_CHARS = 2000
#: On any other runtime a goal pauses, ``runtime_unsupported``.
GOAL_REPORT_RUNTIMES = runtimes_with(lambda entry: entry.reports_goals)
GOAL_UNSUPPORTED = (
    "This task's agent cannot report progress on a goal, so it cannot have one. "
    "Start a task with another agent to use a goal."
)

GoalState = Literal["active", "paused", "complete"]
#: The model said so in a valid report; the platform verifies nothing itself.
CompletionBasis = Literal["model_reported"]


class GoalLimits(BaseModel):
    """The goal bounds advertised to clients. Rounds have none."""

    max_objective_chars: int = MAX_OBJECTIVE_CHARS


class GoalConflict(Refused):
    """A write made against a revision the goal has already moved past."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "goal_revision_conflict",
            "This goal changed while you were editing it. Reload and try again.",
        )


class GoalView(BaseModel):
    """The conversation's goal as its owner reads it."""

    goal_id: str
    objective: str
    state: GoalState
    revision: int
    #: ``None`` is no limit, the ordinary case.
    max_rounds: int | None = None
    rounds_used: int
    pause_reason: GoalPauseReason | None = None
    pause_detail: str | None = None
    completion_basis: CompletionBasis | None = None
    completed_by_job_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


__all__ = [
    "GOAL_REPORT_RUNTIMES",
    "GOAL_UNSUPPORTED",
    "MAX_OBJECTIVE_CHARS",
    "MAX_REASON_CHARS",
    "CompletionBasis",
    "GoalConflict",
    "GoalLimits",
    "GoalState",
    "GoalView",
]

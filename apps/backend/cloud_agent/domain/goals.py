"""Goal vocabulary: its bounds and states, why it paused, what a turn reported, what happens next.

A goal's ``revision`` moves on every accepted write and never resets. Its ``goal_id`` is the
identity of the objective, and replacing the objective mints a new one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from cloud_agent.domain.errors import Refused
from cloud_agent_shared.runtime_catalog import runtimes_with
from cloud_agent_shared.storable_text import storable_text

#: Carried verbatim in every turn's prompt.
MAX_OBJECTIVE_CHARS = 4000
MAX_REASON_CHARS = 2000
#: The longest refusal detail its column takes.
_MAX_DETAIL_CHARS = 500
#: On any other runtime a goal pauses, ``runtime_unsupported``.
GOAL_REPORT_RUNTIMES = runtimes_with(lambda entry: entry.reports_goals)
GOAL_UNSUPPORTED = (
    "This task's agent cannot report progress on a goal, so it cannot have one. "
    "Start a task with another agent to use a goal."
)

GoalState = Literal["active", "paused", "complete"]
#: The model said so in a valid report; the platform verifies nothing itself.
CompletionBasis = Literal["model_reported"]

#: Why an ``active`` goal stopped continuing by itself. ``fork`` is recorded on the child: a fork
#: copies an objective without inheriting the authority to run it. ``round_limit`` applies only when
#: the owner stated a bound; resuming releases it.
GoalPauseReason = Literal[
    "user",
    "fork",
    "needs_input",
    "round_limit",
    "execution_failed",
    "cancelled",
    "report_invalid",
    "report_unavailable",
    "runtime_unsupported",
    "context_lost",
    "access_denied",
    "scheduling_failed",
    "archived",
]

#: The detail of a wakeup that was put back because of a waiting message. What ends that wait looks
#: for these words, and makes the wakeup due.
WAITS_FOR_MESSAGE = "a waiting message could not be checked yet; retrying"
#: The detail of a wakeup that is parked behind a turn.
WAITS_FOR_TURN = "waiting for the turn already in this conversation"

GoalReportOutcome = Literal["complete", "needs_input"]
#: ``absent`` and ``valid`` are the two answers the platform acts on directly.
#: ``invalid`` and ``unavailable`` pause: a report that could not be read is not
#: the same fact as a report that was not made.
GoalReportParse = Literal["absent", "valid", "invalid", "unavailable"]


@dataclass(frozen=True)
class GoalReport:
    """What one turn said about the goal, and why."""

    outcome: GoalReportOutcome
    reason: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedGoalReport:
    """The outcome of reading one final message, with a reason when it failed."""

    result: GoalReportParse
    report: GoalReport | None = None
    #: Machine-readable reason a report was refused or could not be read.
    detail: str | None = None


@dataclass(frozen=True)
class GoalReportEnvelope:
    """One turn's answer about its goal, as the control plane stores it.

    It is what the model said, never something the platform verified. It names no job, attempt,
    lease or goal: the authenticated execution context binds those.
    """

    parse_result: GoalReportParse
    outcome: GoalReportOutcome | None = None
    reason: str | None = None
    detail: str | None = None

    @classmethod
    def from_parsed(cls, parsed: ParsedGoalReport) -> GoalReportEnvelope:
        """The envelope for one parsed final message.

        The report's JSON escapes can spell characters Postgres does not keep, and a
        refusal's detail quotes a field name of any length. Either would fail the write
        that ends the turn, on every retry.
        """
        report = parsed.report
        return cls(
            parse_result=parsed.result,
            outcome=report.outcome if report is not None else None,
            reason=storable_text(report.reason) if report is not None else None,
            detail=(
                storable_text(parsed.detail)[:_MAX_DETAIL_CHARS]
                if parsed.detail is not None
                else None
            ),
        )


#: What the platform does next. ``none`` covers every state that is not
#: ``active``, every case where another turn already owns the outcome, and
#: "yield to the message a person already queued".
GoalActionKind = Literal["none", "queue_work_round", "complete", "pause"]


@dataclass(frozen=True)
class GoalAction:
    """The one thing to persist, and what goes with it."""

    kind: GoalActionKind
    reason: GoalPauseReason | None = None
    message: str | None = None
    #: ``complete`` only: the name of the evidence the platform accepted.
    completion_basis: str | None = None


class GoalConflict(Refused):
    """A write made against a revision the goal has already moved past."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "goal_revision_conflict",
            "This goal changed while you were editing it. Reload and try again.",
        )

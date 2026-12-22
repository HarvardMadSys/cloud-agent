"""Goal vocabulary: why a goal paused, what a turn reported, what happens next."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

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
    "quota_unavailable",
    "scheduling_failed",
    "archived",
]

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
    #: A list: the JSONB column's driver does not encode a tuple.
    evidence: list[str] | None = None
    detail: str | None = None
    #: Which final message this was read from, for the audit trail.
    source_digest: str | None = None

    @classmethod
    def from_parsed(
        cls, parsed: ParsedGoalReport, *, source_digest: str | None
    ) -> GoalReportEnvelope:
        """The envelope for one parsed final message."""
        report = parsed.report
        return cls(
            parse_result=parsed.result,
            outcome=report.outcome if report is not None else None,
            reason=report.reason if report is not None else None,
            evidence=list(report.evidence) if report is not None else None,
            detail=parsed.detail,
            source_digest=source_digest,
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

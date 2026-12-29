"""Attempts as they are read: when they ran, what they add up to, and their spans."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, NamedTuple

from cloud_agent_shared.trajectory.records import ATTEMPT

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.domain.attempt_totals import AttemptTotals
    from cloud_agent_shared.trajectory.records import State
    from cloud_agent_shared.trajectory.spans import Span

#: How a span stands. One still open when its attempt ended is ``left``, such as a background
#: command, or ``lost`` if the attempt itself was cut off.
type Standing = State | Literal["left", "lost"]
#: How a stage of a startup stands. Nothing of a startup goes on after its attempt, so one that was
#: still open then is ``lost``.
type StageStanding = State | Literal["lost"]


def stage_standing(state: State, attempt_status: str) -> StageStanding:
    """How a stage stands that was recorded as ``state``, now that its attempt has this status."""
    return "lost" if state == "open" and attempt_status != "running" else state


@dataclass(frozen=True, slots=True, kw_only=True)
class Attempt:
    """One run of a turn: when it ran and what it adds up to."""

    id: int
    no: int
    #: ``running``, ``finished``, or how it was cut off.
    status: str
    continuity_mode: str | None
    context_status: str | None
    #: When a host claimed the turn, before its container was started.
    started_at: datetime
    finished_at: datetime | None
    #: None if it has no spans.
    totals: AttemptTotals | None

    @property
    def duration_ms(self) -> int | None:
        """How long it ran, or None while it runs."""
        if self.finished_at is None:
            return None
        return max(0, int((self.finished_at - self.started_at).total_seconds() * 1000))

    @property
    def tools_ms(self) -> int | None:
        """The time during which at least one tool call ran, unless one has no known length."""
        if self.totals is None or self.totals.untimed_tool_calls:
            return None
        return self.totals.tools_ms

    @property
    def tools_exact(self) -> bool:
        """Whether the sandbox measured all of the time that its tool calls ran."""
        return self.totals is not None and self.totals.tools_exact


class OwnTurn(NamedTuple):
    """An owner's turn with its attempts, oldest first."""

    attempts: list[Attempt]
    model_connection_id: str | None
    #: Of two reads of a turn, the one whose version is greater saw all that the other did.
    version: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptTrajectory:
    """One run of a turn and what was read of its spans, in the order they were opened."""

    attempt: Attempt
    spans: tuple[Span, ...]
    #: Whether it has more spans of the kinds that were asked for.
    cut: bool

    def standing(self, span: Span) -> Standing:
        """How ``span`` stands, now that the attempt runs or has ended."""
        if span.kind == "stage":
            return stage_standing(span.state, self.attempt.status)
        if span.state != "open" or self.attempt.status == "running":
            return span.state
        if self.attempt.status != "finished":
            return "lost"
        return "done" if span.no == ATTEMPT else "left"

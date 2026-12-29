"""An attempt's trajectory as it is read: when it ran, and its spans."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from cloud_agent_shared.trajectory.records import ATTEMPT

if TYPE_CHECKING:
    from datetime import datetime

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
class AttemptTime:
    """One run of a turn, how long it took and how much of that its tools did."""

    id: int
    no: int
    #: ``running``, ``finished``, or how it was cut off.
    status: str
    continuity_mode: str | None
    context_status: str | None
    #: When a host claimed the turn, before its container was started.
    started_at: datetime
    finished_at: datetime | None
    #: The time during which at least one tool call ran, so never more than the attempt took. None
    #: if the attempt has no spans, or if it is not known how long a call ran. A call that the
    #: runtime told of only once it was over counts for no time.
    tools_ms: int | None
    #: Whether the sandbox measured every one of the calls that this time is made of.
    tools_exact: bool

    @property
    def duration_ms(self) -> int | None:
        """How long it ran, or None while it runs."""
        if self.finished_at is None:
            return None
        return max(0, int((self.finished_at - self.started_at).total_seconds() * 1000))


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptTrajectory:
    """One run of a turn and what was read of its spans, in the order they were opened."""

    time: AttemptTime
    spans: tuple[Span, ...]
    #: Whether it has more spans of the kinds that were asked for.
    cut: bool

    def standing(self, span: Span) -> Standing:
        """How ``span`` stands, now that the attempt runs or has ended."""
        if span.kind == "stage":
            return stage_standing(span.state, self.time.status)
        if span.state != "open" or self.time.status == "running":
            return span.state
        if self.time.status != "finished":
            return "lost"
        return "done" if span.no == ATTEMPT else "left"

"""Trajectories as they are read: an attempt, a page of a conversation, a running turn's news.

An input, an output and what else a span says are JSON text here, as Postgres prints it: whoever
reads them sends them on, and most of a page is made of them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, NamedTuple

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.domain.attempt_totals import AttemptTotals
    from cloud_agent_shared.trajectory.records import State
    from cloud_agent_shared.trajectory.spans import Span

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
    #: Whether its log has all that was stored of it. One without a whole log is told of as if it
    #: had none, and gets one once it is over. This goes when the events do.
    whole: bool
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


@dataclass(frozen=True, slots=True, kw_only=True)
class ToldSpan:
    """A span with what went into it, what came out of it and what else was said, as JSON text."""

    span: Span
    #: None for one that has none, as for the output.
    input: str | None
    #: Of an open span, the text it had grown.
    output: str | None
    #: An object.
    data: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptLog:
    """One run of a turn, and spans of it as its log told of them up to the record ``seq``."""

    job_id: str
    turn_no: int
    attempt: Attempt
    seq: int
    #: In the order they were opened.
    spans: tuple[ToldSpan, ...]


@dataclass(frozen=True, slots=True, order=True)
class LogPlace:
    """A record's place in a turn's log, which is that of its attempts one after another."""

    attempt_id: int = 0
    seq: int = 0

    def __str__(self) -> str:
        """As a stream names it."""
        return f"{self.attempt_id}.{self.seq}"


@dataclass(frozen=True, slots=True)
class HistoryPlace:
    """Where a page of a conversation's history ended: after a span that an attempt opened.

    What is left of the attempt is read as its log stood at ``seq``, so that its spans are all as
    of one moment.
    """

    attempt_id: int
    opened: int
    seq: int

    def __str__(self) -> str:
        """As the next page is asked for."""
        return f"{self.attempt_id}.{self.opened}.{self.seq}"


@dataclass(frozen=True, slots=True, kw_only=True)
class LogPage:
    """Records of an attempt's log, in order."""

    records: list[StoredRecord]
    #: Whether more may follow.
    more: bool
    #: Whether the log has all that was stored of the attempt.
    whole: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoryPage:
    """Attempts of a conversation, the newest first."""

    attempts: tuple[AttemptLog, ...]
    #: Where to read on. None: these are the last.
    next: HistoryPlace | None


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredRecord:
    """A record as it is stored: ``value`` is the JSON text of the fields that have no column."""

    attempt_id: int
    seq: int
    no: int
    record: str
    at: datetime | None
    stored_at: datetime
    value: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnState:
    """How a turn stands, as its page needs it while it runs."""

    state: str
    current_attempt_id: int | None
    waiting_for_sign_in: bool
    published_pr_url: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnNews:
    """What a turn's log gained after a place, and how the turn and its attempts then stood."""

    records: list[StoredRecord]
    #: The last place that was looked at. Records that nobody is shown may stand there.
    through: LogPlace
    #: Whether more records may follow.
    more: bool
    turn: TurnState
    #: Changes whenever the state of an attempt does, or whether its log is whole.
    attempts: str


class ConversionPass(NamedTuple):
    """What one window of attempts still needed, and where the next older one starts."""

    #: Events read, or spans summed up again, for the attempts that lacked something, and how many
    #: attempts those are.
    events: int
    attempts: int
    #: Whether every ended attempt of the window is now converted.
    settled: bool
    #: The window's oldest attempt, to pass as ``before`` next; None when nothing is older.
    oldest: int | None

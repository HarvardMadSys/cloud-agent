"""A turn's attempts and spans as the API returns them."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Any, Final, Literal, TypedDict

from pydantic import BaseModel, Field, model_validator

from cloud_agent.schemas.resources import (
    AgentAttemptSummary,
    TurnResourceSummary,
)
from cloud_agent_shared.trajectory.facts import (
    Kind,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.trajectory.records import (  # noqa: TC001 — as above.
    Clock,
    Ending,
    State,
)

MAX_TIMED_TURNS: Final = 100
MAX_TIMED_ATTEMPTS: Final = 2_000
#: The most spans in one answer. A host reports at most 4,096 processes of an attempt.
MAX_SPANS: Final = 5_000


class SpanFacts(TypedDict, total=False):
    """What a span holds beside its times, as ``cloud_agent_shared.trajectory.facts`` says it.

    A fact that is not known is absent. ``member_window`` is left out: only the admin pages show
    it, in a form of its own.
    """

    prompt_tokens: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    reasoning_tokens: int
    counted_through: int
    process_observer: str
    process_observation_complete: bool
    process_events_lost: int
    processes_truncated: bool
    model: str
    stop_reason: str
    context_window: int
    response_id: str
    summary: bool
    input_truncated: bool
    output_truncated: bool
    call_id: str
    block_id: str
    server: str
    status: str
    exit_code: int
    read_ms: int
    returned_ms: int
    returned_exact: bool
    process_resources_partial: bool
    protocol: str
    status_code: int
    first_byte_ms: int
    request_bytes: int
    response_bytes: int
    provider_request_id: str
    prefix: str
    pid: int
    ppid: int
    uid: int
    calls: list[int]
    executable: str
    cpu_usec: int
    mem_peak_bytes: int
    io_read_bytes: int
    io_write_bytes: int
    startup_path: str
    container_action: str
    resident_action: str
    workspace_action: str


class SpanView(BaseModel):
    """One thing that happened in an attempt, without its texts."""

    #: Its number in the attempt; 0 is the attempt itself.
    no: int
    kind: Kind
    #: The tool, the model, the program or the event.
    name: str | None = None
    #: The span that caused it.
    parent: int = 0
    #: The tool call whose subagent did it; null for the main agent.
    agent: int | None = None
    #: One that is open although its attempt is over was left running, or lost with the attempt.
    state: State
    started_at: datetime | None = None
    duration_ms: int | None = None
    #: Measured in the sandbox, read from the agent's output, or the time it was stored.
    clock: Clock
    facts: SpanFacts


class AgentTrajectoryAttemptTiming(AgentAttemptSummary):
    """When an attempt ran, and how long at least one of its tool calls did."""

    #: ``running``, ``finished``, or how it was cut off.
    status: str
    #: Whether what was recorded of it can be read. If not, it has no spans here and its turn's
    #: stream sends no record of it: a later read of the conversation has them, once it is over.
    whole: bool
    #: Null for an attempt that has no spans, or a call without a length.
    tool_time_ms: int | None = None
    #: Whether the sandbox measured each of the calls.
    tool_timing_exact: bool = False


class AgentAttemptTrajectory(AgentTrajectoryAttemptTiming):
    """An attempt and those of its spans that were asked for, in the order they were opened."""

    spans: list[SpanView]
    #: Whether there are more than one answer has.
    spans_cut: bool = False


class AdminAttemptTrajectory(AgentAttemptTrajectory):
    """An attempt's tool calls and processes, and what the sandbox measured of them together."""

    #: Null is "not measured here", never zero.
    member_window: TurnResourceSummary | None = None


class AgentTurnAttempt(AgentTrajectoryAttemptTiming):
    """An attempt with the turn it is of."""

    job_id: str
    turn_no: int


class ToldSpanView(SpanView):
    """A span with what went into it and what came out of it."""

    #: What a tool was called with, or the text of a message.
    input: Any = None
    #: What a tool returned, or the text of an answer. Of an open span, its text so far.
    output: Any = None
    #: What else was said of it, by name.
    data: dict[str, Any]


class AgentAttemptLog(AgentTurnAttempt):
    """An attempt and its spans as they were when its log ended at ``seq``."""

    #: The place in the log after which the turn's stream goes on.
    seq: int
    #: In the order they were opened.
    spans: list[ToldSpanView]


class AgentThreadTrajectory(BaseModel):
    """A page of a conversation's attempts, the newest first."""

    #: An attempt too large for a page goes on at the top of the next one.
    attempts: list[AgentAttemptLog]
    #: What to ask for the next page with. Null: there is none.
    next: str | None


class _RecordView(BaseModel):
    """What every record of a log has. A field that says nothing is absent."""

    attempt_id: int
    #: Its place in the attempt's log.
    seq: int
    #: The span it is about.
    no: int
    at: datetime | None = None
    #: When the database stored it. A stream leaves it out.
    stored_at: datetime | None = None


class OpenedView(_RecordView):
    """A span began. One that was over by then has its end too."""

    record: Literal["open"]
    kind: Kind
    clock: Clock = "read"
    parent: int = 0
    agent: int | None = None
    name: str | None = None
    input: Any = None
    state: State = "open"
    duration_ms: int | None = None
    output: Any = None
    facts: SpanFacts = Field(default_factory=SpanFacts)
    data: dict[str, Any] = Field(default_factory=dict)


class GrownView(_RecordView):
    """A piece of a span's text."""

    record: Literal["grow"]
    text: str
    #: It takes the place of the text so far.
    reset: bool = False


class WindowView(BaseModel):
    """A start and a length known better than the times of the records."""

    started_at: datetime
    duration_ms: int
    #: Absent: they were measured.
    clock: Literal["exact", "read"] = "exact"


class NotedView(_RecordView):
    """Something that was learned of a span."""

    record: Literal["note"]
    window: WindowView | None = None
    facts: SpanFacts = Field(default_factory=SpanFacts)
    data: dict[str, Any] = Field(default_factory=dict)


class EndedView(_RecordView):
    """A span ended."""

    record: Literal["end"]
    state: Ending = "done"
    #: Absent: what came out is the text it grew.
    output: Any = None
    facts: SpanFacts = Field(default_factory=SpanFacts)
    data: dict[str, Any] = Field(default_factory=dict)


RecordView = Annotated[
    OpenedView | GrownView | NotedView | EndedView, Field(discriminator="record")
]


class AgentAttemptRecords(BaseModel):
    """A page of an attempt's log, oldest first."""

    records: list[RecordView]
    #: Whether more may follow the last one.
    has_more: bool
    #: Whether the log has all that was stored of the attempt. One from before the update has not,
    #: until it is converted.
    whole: bool


class AgentTrajectoryTimingRequest(BaseModel):
    """The caller's turns whose times are asked for."""

    job_ids: list[Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00]+$")]] = (
        Field(min_length=1, max_length=MAX_TIMED_TURNS)
    )

    @model_validator(mode="after")
    def unique_jobs(self) -> AgentTrajectoryTimingRequest:
        """Refuse repeated ids."""
        if len(set(self.job_ids)) != len(self.job_ids):
            raise ValueError("job_ids must be unique")
        return self


class AgentTrajectoryJobTiming(BaseModel):
    """The attempts of one requested turn; a queued one has none yet."""

    job_id: str
    attempts: list[AgentTrajectoryAttemptTiming] = Field(default_factory=list)


class AgentTrajectoryTimingResponse(BaseModel):
    """The turns in the order of the request, each with its attempts oldest first."""

    jobs: list[AgentTrajectoryJobTiming]

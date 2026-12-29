"""A turn's attempts and spans as the API returns them."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Final, Literal, TypedDict

from pydantic import BaseModel, Field, model_validator

from cloud_agent.schemas.resources import (
    AgentAttemptSummary,
    TurnResourceSummary,
)
from cloud_agent_shared.trajectory.facts import (
    Kind,  # noqa: TC001 — Pydantic resolves annotations at runtime.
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
    #: ``left`` and ``lost``: it was open when its attempt finished, or was cut off.
    state: Literal["open", "done", "failed", "stopped", "left", "lost"]
    started_at: datetime | None = None
    duration_ms: int | None = None
    #: Measured in the sandbox, read from the agent's output, or the time it was stored.
    clock: Literal["exact", "read", "stored"]
    facts: SpanFacts


class AgentTrajectoryAttemptTiming(AgentAttemptSummary):
    """When an attempt ran, and how long at least one of its tool calls did."""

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

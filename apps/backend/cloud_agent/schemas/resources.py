"""Attempt, tool, process, and per-member turn resource measurement models."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.schemas._host_reports import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    ReportedText,
    ReportedTime,
)
from cloud_agent_shared.storable_fields import DbBigint, DbInteger, StorableName

MAX_TRAJECTORY_TIMING_JOBS: Final = 100
MAX_TRAJECTORY_TIMING_ATTEMPTS: Final = 2_000


class ToolCallResources(BaseModel):
    """Timing and attributable process resources for one tool call.

    A call that ran alongside others has its numbers in the ``shared`` fields, with
    ``overlap_n`` above one: upper bounds, to be presented as such.
    """

    call_seq: int
    tool_use_id: str
    tool_name: str
    #: ``exact`` from the sandbox's own hooks; ``message`` brackets the call from its events.
    timing_source: str = "message"
    #: Null for a call recorded before start times were.
    started_at: datetime | None = None
    #: Null for a call that never returned.
    duration_ms: int | None = None
    sample_count: int = 0
    #: Calls whose windows shared these readings, including this one.
    overlap_n: int = 1
    #: How much of the call the readings span.
    measured_span_ms: int | None = None
    cpu_usec_exclusive: int | None = None
    cpu_usec_shared: int | None = None
    mem_peak_exclusive_bytes: int | None = None
    mem_peak_shared_bytes: int | None = None
    #: Zero proves none only when the attempt's process observation is complete.
    process_count: int = 0
    #: From the guest kernel's exit-time accounting of the processes this call alone
    #: started: CPU and I/O are sums, the peak is the largest single process.
    process_cpu_usec: int | None = None
    process_mem_peak_bytes: int | None = None
    process_io_read_bytes: int | None = None
    process_io_write_bytes: int | None = None
    #: True when a process was left out (shared, or still running), so the numbers are floors.
    process_resources_partial: bool = False


class ProcessObservation(BaseModel):
    """One process created during a turn, observed by the Kata guest kernel."""

    process_seq: int
    uid: int
    pid: int
    tgid: int
    ppid: int | None = None
    comm: str
    executable: str | None = None
    #: Null for a process recorded before start times were.
    started_at: datetime | None = None
    #: Relative to the turn's observer cursor, not wall clock.
    started_offset_ms: int
    duration_ms: int | None = None
    exit_code: int | None = None
    observed_fork: bool = False
    observed_exec: bool = False
    observed_exit: bool = False
    #: Every plausible call when tool windows overlap; empty is unassigned.
    tool_call_seqs: list[int] = Field(default_factory=list)
    #: Exit-time accounting for the thread group; null, never zero, where unmeasured.
    cpu_usec: int | None = None
    mem_peak_bytes: int | None = None
    io_read_bytes: int | None = None
    io_write_bytes: int | None = None
    #: Through read/write, which count pipes and caches too.
    io_rchar_bytes: int | None = None
    io_wchar_bytes: int | None = None


#: ``available`` is complete within its declared method and scope; ``partial`` is a
#: measured lower bound; ``unavailable`` carries no number.
ResourceMetricStatus = Literal["available", "partial", "unavailable"]

#: A bounded enum, so nothing free-form from a guest can reach a page.
TurnResourceReasonCode = Literal[
    "missing_thread_baseline",
    "counter_regressed",
    "thread_identity_conflict",
    "observer_restarted",
    "ring_loss",
    "filesystem_attribution_unverified",
    "pss_unreadable",
    "address_space_share_unverified",
    "sampling_over_budget",
    "window_prefix_retained",
    "observer_unavailable",
    "not_a_kata_guest",
    #: Attempts measured by different methods, which are never added together.
    "source_mismatch",
    #: The live census and the settled exits disagree beyond tolerance; the larger is a floor.
    "estimates_diverged",
]

#: What one member did inside a shared sandbox: not the platform cost of a task.
TURN_RESOURCE_SCOPE: Final[Literal["member_execution_window"]] = "member_execution_window"

#: Summaries from different sources are never added together.
TURN_RESOURCE_SOURCE: Final[Literal["kata-guest-member-window-v1"]] = "kata-guest-member-window-v1"

TurnResourceState = Literal["collecting", "final"]


class TurnCpuResources(BaseModel):
    """One member's own scheduler time in the window, summed over threads.

    It may exceed wall-clock duration.
    """

    status: ResourceMetricStatus
    method: Literal["live_and_exit_task_counters"]
    usec: DbBigint | None = Field(None, ge=0)
    #: The sandbox's CPU quota, shared by its members; null when there is none.
    capacity_cores: float | None = Field(..., gt=0, allow_inf_nan=False, strict=True)
    reason_codes: list[TurnResourceReasonCode] = Field(default_factory=list)

    @model_validator(mode="after")
    def status_matches_the_number(self) -> TurnCpuResources:
        """Refuse a status that its own evidence contradicts."""
        if self.status == "unavailable" and self.usec is not None:
            raise ValueError("an unavailable CPU measurement cannot carry a value")
        if self.status == "available" and self.usec is None:
            raise ValueError("an available CPU measurement needs a value")
        return self


class TurnMemoryResources(BaseModel):
    """The sampled peak of the member's proportional set size (PSS).

    PSS shares mapped pages between users; it is not machine memory, and RSS is never
    substituted for it.
    """

    status: ResourceMetricStatus
    method: Literal["sampled_member_pss"]
    peak_bytes: DbBigint | None = Field(None, ge=0)
    sample_interval_ms: DbBigint = Field(..., gt=0)
    #: Cycles in which every one of the member's address spaces read cleanly.
    valid_samples: DbBigint = Field(0, ge=0)
    expected_samples: DbBigint = Field(0, ge=0)
    max_gap_ms: DbBigint = Field(0, ge=0)
    reason_codes: list[TurnResourceReasonCode] = Field(default_factory=list)

    @model_validator(mode="after")
    def status_matches_the_number(self) -> TurnMemoryResources:
        """Refuse a peak with no complete cycle, and a cycle count that inverts."""
        if self.status == "unavailable" and self.peak_bytes is not None:
            raise ValueError("an unavailable memory measurement cannot carry a peak")
        if self.status == "available" and self.peak_bytes is None:
            raise ValueError("an available memory measurement needs a peak")
        if self.valid_samples > self.expected_samples:
            raise ValueError("valid PSS cycles cannot exceed the planned cycles")
        return self


class TurnStorageIoResources(BaseModel):
    """Storage I/O the kernel charged to the member's own tasks, not what the disk did.

    ``rchar``/``wchar`` are absent on purpose: they count pipes and sockets too.
    """

    status: ResourceMetricStatus
    method: Literal["task_io_accounting"]
    read_bytes: DbBigint | None = Field(None, ge=0)
    write_bytes: DbBigint | None = Field(None, ge=0)
    reason_codes: list[TurnResourceReasonCode] = Field(default_factory=list)

    @model_validator(mode="after")
    def status_matches_the_numbers(self) -> TurnStorageIoResources:
        """Refuse a status its own counters contradict."""
        measured = self.read_bytes is not None or self.write_bytes is not None
        if self.status == "unavailable" and measured:
            raise ValueError("an unavailable storage measurement cannot carry counters")
        if self.status != "unavailable" and not measured:
            raise ValueError("a measured storage window needs at least one counter")
        return self


class TurnResourceWindow(BaseModel):
    """Where the measurement actually reached, on the guest's monotonic clock."""

    duration_ms: DbBigint = Field(..., ge=0)
    #: Below ``duration_ms`` this is a prefix, and the missing tail is never filled in.
    observed_through_ms: DbBigint = Field(..., ge=0)
    #: What the measurement's own boundary scans cost.
    open_scan_ms: DbBigint = Field(0, ge=0)
    close_scan_ms: DbBigint = Field(0, ge=0)

    @model_validator(mode="after")
    def observed_cannot_exceed_the_window(self) -> TurnResourceWindow:
        """A prefix is shorter than or equal to the window it is part of."""
        if self.observed_through_ms > self.duration_ms:
            raise ValueError("an observation cannot reach past the window's end")
        return self


class WorkerTurnResourcesRequest(BaseModel):
    """One cumulative ``member_execution_window`` snapshot for one attempt.

    ``report_seq`` is monotonic per ``measurement_id``, so a retry cannot accumulate.
    """

    schema_version: Literal[1] = 1
    measurement_id: StorableName = Field(..., min_length=8, max_length=64)
    report_seq: DbBigint = Field(..., ge=1)
    state: TurnResourceState
    scope: Literal["member_execution_window"] = TURN_RESOURCE_SCOPE
    source: Literal["kata-guest-member-window-v1"] = TURN_RESOURCE_SOURCE
    window: TurnResourceWindow
    cpu: TurnCpuResources
    memory: TurnMemoryResources
    storage_io: TurnStorageIoResources

    @model_validator(mode="after")
    def a_final_report_states_a_complete_window(self) -> WorkerTurnResourcesRequest:
        """A window prefix stays ``collecting``, or it would read as a finished turn."""
        if self.state == "final" and self.window.observed_through_ms < self.window.duration_ms:
            raise ValueError("a final turn resource report cannot describe a window prefix")
        return self


class TurnResourceSummary(BaseModel):
    """One attempt's whole-turn member execution window, as read.

    A stored ``collecting`` snapshot of an ended attempt reads as ``interrupted``.
    """

    measurement_id: str
    state: Literal["collecting", "final", "interrupted"]
    source: str
    received_at: datetime | None = None
    window: TurnResourceWindow
    cpu: TurnCpuResources
    memory: TurnMemoryResources
    storage_io: TurnStorageIoResources


class AttemptResources(BaseModel):
    """One attempt's telemetry.

    ``coverage = 0`` with null counters means "turn totals unavailable", not zero use.
    ``turn_summary`` is reported and populated independently of the rest.
    """

    cpu_usec: int | None = None
    mem_peak_bytes: int | None = None
    mem_avg_bytes: int | None = None
    io_read_bytes: int | None = None
    io_write_bytes: int | None = None
    net_rx_bytes: int | None = None
    net_tx_bytes: int | None = None
    sample_count: int = 0
    #: Fraction of the attempt window actually sampled, 0..1.
    coverage: float = 0.0
    sampler_version: str | None = None
    #: The union of the tool calls' windows, not their sum; null where not measured.
    tool_time_ms: int | None = None
    tool_calls: list[ToolCallResources] = Field(default_factory=list)
    tool_calls_truncated: bool = False
    #: Null where the sandbox was not a Kata guest or its helper was unavailable.
    process_observer: str | None = None
    #: Only true when the observer spanned the turn with no lost/truncated events.
    process_observation_complete: bool = False
    process_events_lost: int = 0
    processes_truncated: bool = False
    processes: list[ProcessObservation] = Field(default_factory=list)
    #: ``None`` is "not measured here", never zero.
    turn_summary: TurnResourceSummary | None = None


class ResourceMetricBrief(BaseModel):
    """One metric's status alone, for the Runs list's compact summary."""

    status: ResourceMetricStatus
    reason_codes: list[TurnResourceReasonCode] = Field(default_factory=list)


class RunResourceSummary(BaseModel):
    """The compact per-turn resource projection the Runs list shows."""

    cpu_usec: int | None = None
    memory_peak_bytes: int | None = None
    state: Literal["collecting", "final", "interrupted"]
    observed_through_ms: int | None = None
    cpu: ResourceMetricBrief
    memory: ResourceMetricBrief
    storage_io: ResourceMetricBrief
    #: A total over four of five executions is not the run's total.
    attempts_measured: int = 0
    attempts_total: int = 0


class AgentAttemptSummary(BaseModel):
    """Identity, continuity and duration without unselected resource details."""

    attempt_id: int
    attempt_no: int
    continuity_mode: Literal["hot", "warm_native"] | None = None
    context_status: Literal["new", "live", "restored", "lost"] | None = None
    # When a host claimed the turn, before its container was started.
    started_at: str | None = None
    duration_ms: int | None = None


class AgentAttemptTelemetry(AgentAttemptSummary):
    """Measurements fetched for one selected execution attempt."""

    resources: AttemptResources | None = None


class AgentTrajectoryTimingRequest(BaseModel):
    """One bounded owner-scoped set of turns whose timing the trajectory needs."""

    job_ids: list[Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00]+$")]] = (
        Field(min_length=1, max_length=MAX_TRAJECTORY_TIMING_JOBS)
    )

    @model_validator(mode="after")
    def unique_jobs(self) -> AgentTrajectoryTimingRequest:
        """Refuse repeated ids."""
        if len(set(self.job_ids)) != len(self.job_ids):
            raise ValueError("job_ids must be unique")
        return self


class AgentTrajectoryAttemptTiming(AgentAttemptSummary):
    """Compact timing needed by the trajectory, without process/resource detail."""

    tool_time_ms: int | None = None
    tool_calls_truncated: bool = False
    tool_timing_exact: bool = False


class AgentTrajectoryJobTiming(BaseModel):
    """Attempt timing for one requested turn, including an empty queued turn."""

    job_id: str
    attempts: list[AgentTrajectoryAttemptTiming] = Field(default_factory=list)


class AgentTrajectoryTimingResponse(BaseModel):
    """Timing rows in the request's job order and each job's attempt order."""

    jobs: list[AgentTrajectoryJobTiming]


class WorkerToolCallResources(BaseModel):
    """One tool call's window, and what the guest observer charged to it.

    No sampled counters: a member shares its container with its siblings.
    """

    model_config = ConfigDict(extra="forbid")

    call_seq: DbInteger = Field(..., ge=1)
    tool_use_id: ReportedText = Field(..., max_length=200)
    tool_name: ReportedText = Field(..., max_length=120)
    timing_source: Literal["message", "exact"] = "message"
    started_at: ReportedTime | None = None
    duration_ms: DbBigint | None = Field(None, ge=0)
    process_count: DbInteger = Field(0, ge=0)
    process_cpu_usec: DbBigint | None = Field(None, ge=0)
    process_mem_peak_bytes: DbBigint | None = Field(None, ge=0)
    process_io_read_bytes: DbBigint | None = Field(None, ge=0)
    process_io_write_bytes: DbBigint | None = Field(None, ge=0)
    process_resources_partial: bool = False

    @property
    def has_process_resources(self) -> bool:
        """Whether any exit-accounted counter was charged to this call."""
        return (
            self.process_cpu_usec is not None
            or self.process_mem_peak_bytes is not None
            or self.process_io_read_bytes is not None
            or self.process_io_write_bytes is not None
        )

    @model_validator(mode="after")
    def process_resources_need_a_process(self) -> WorkerToolCallResources:
        """A call no process was attributed to cannot carry process resources."""
        if self.process_count == 0 and (
            self.has_process_resources or self.process_resources_partial
        ):
            raise ValueError("a call with no attributed process cannot carry process resources")
        return self


class WorkerProcessObservation(BaseModel):
    """One bounded guest-kernel process identity reported by the sandbox manager."""

    process_seq: DbInteger = Field(..., ge=1)
    uid: DbBigint = Field(..., ge=0)
    pid: DbBigint = Field(..., ge=1)
    tgid: DbBigint = Field(..., ge=1)
    ppid: DbBigint | None = Field(None, ge=1)
    comm: ReportedText = Field(..., min_length=1, max_length=64)
    executable: ReportedText | None = Field(None, max_length=512)
    started_at: ReportedTime | None = None
    started_offset_ms: DbBigint = Field(..., ge=0)
    duration_ms: DbBigint | None = Field(None, ge=0)
    exit_code: int | None = Field(None, ge=0, le=255)
    observed_fork: bool = False
    observed_exec: bool = False
    observed_exit: bool = False
    tool_call_seqs: list[Annotated[DbInteger, Field(ge=1)]] = Field(
        default_factory=list, max_length=500
    )
    cpu_usec: DbBigint | None = Field(None, ge=0)
    mem_peak_bytes: DbBigint | None = Field(None, ge=0)
    io_read_bytes: DbBigint | None = Field(None, ge=0)
    io_write_bytes: DbBigint | None = Field(None, ge=0)
    io_rchar_bytes: DbBigint | None = Field(None, ge=0)
    io_wchar_bytes: DbBigint | None = Field(None, ge=0)

    @model_validator(mode="after")
    def counters_need_an_observed_exit(self) -> WorkerProcessObservation:
        """Exit-time accounting cannot describe a process that has not exited."""
        if not self.observed_exit and any(
            value is not None
            for value in (
                self.cpu_usec,
                self.mem_peak_bytes,
                self.io_read_bytes,
                self.io_write_bytes,
                self.io_rchar_bytes,
                self.io_wchar_bytes,
            )
        ):
            raise ValueError("a process that has not exited cannot carry exit counters")
        return self


class WorkerResourcesRequest(BaseModel):
    """One closed attempt's resource and timing telemetry, reported by the runner.

    A container delta is never one member's work, so a report has no aggregate counters.
    """

    model_config = ConfigDict(extra="forbid")

    sampler_version: Literal["shared-member-v1"]
    #: The runner caps at the same number, and says so in ``tool_calls_truncated``.
    tool_calls: list[WorkerToolCallResources] = Field(default_factory=list, max_length=500)
    tool_calls_truncated: bool = False
    tool_time_ms: DbBigint | None = Field(None, ge=0)
    process_observer: Literal["kata-guest-ebpf-v1"] | None = None
    process_observation_complete: bool = False
    process_events_lost: DbBigint = Field(0, ge=0)
    processes_truncated: bool = False
    processes: list[WorkerProcessObservation] = Field(default_factory=list, max_length=4096)

    def _check_process_references(self, call_seqs: list[int]) -> None:
        """Refuse process rows that do not match the tool calls they name."""
        known_call_seqs = set(call_seqs)
        observed_process_counts = dict.fromkeys(known_call_seqs, 0)
        for process in self.processes:
            referenced = process.tool_call_seqs
            if len(referenced) != len(set(referenced)):
                raise ValueError("a process cannot reference the same tool call twice")
            if not set(referenced).issubset(known_call_seqs):
                raise ValueError("a process cannot reference an absent tool call")
            for call_seq in referenced:
                observed_process_counts[call_seq] += 1
        if any(
            call.process_count != observed_process_counts[call.call_seq] for call in self.tool_calls
        ):
            raise ValueError("tool process_count must match the attached process rows")

    @model_validator(mode="after")
    def completeness_flags_match_their_evidence(self) -> WorkerResourcesRequest:
        """Refuse combinations that would make a gap render as certainty."""
        call_seqs = [call.call_seq for call in self.tool_calls]
        if len(call_seqs) != len(set(call_seqs)):
            raise ValueError("tool call sequence numbers must be unique")
        process_seqs = [process.process_seq for process in self.processes]
        if len(process_seqs) != len(set(process_seqs)):
            raise ValueError("process sequence numbers must be unique")

        self._check_process_references(call_seqs)

        if self.tool_calls_truncated and self.tool_time_ms is not None:
            raise ValueError("a truncated tool-window list cannot support a time split")
        if (
            any(call.duration_ms is None for call in self.tool_calls)
            and self.tool_time_ms is not None
        ):
            raise ValueError("an unfinished tool call cannot support a complete time split")
        if self.process_observation_complete and (
            self.process_observer is None
            or self.process_events_lost != 0
            or self.processes_truncated
        ):
            raise ValueError("complete process observation contradicts its loss metadata")
        if self.process_observer is None and (
            self.processes
            or self.process_events_lost > 0
            or self.processes_truncated
            or any(
                call.process_count > 0
                or call.has_process_resources
                or call.process_resources_partial
                for call in self.tool_calls
            )
        ):
            raise ValueError("process rows require a named guest observer")
        return self

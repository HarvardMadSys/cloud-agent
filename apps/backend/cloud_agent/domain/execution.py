"""Job, attempt and event lifecycle values."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, TypedDict

from cloud_agent.domain.errors import Refused

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.goals import GoalReportOutcome, GoalReportParse


class LeaseLost(Refused):
    """An attempt that no longer holds its job's lease, so a host may do nothing more for it."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "lease_lost",
            "This attempt no longer holds the job lease; stop all work immediately.",
        )


class ReportedEvent(NamedTuple):
    """One event of an attempt, to be stored after those before it."""

    event_type: str
    payload: dict[str, Any] | None
    #: The runner's own number for it, so that a repeated upload stores it once.
    event_seq: int | None = None
    #: When it happened, where it happened. None is "not known"; the row's own time says when it
    #: arrived.
    occurred_at: datetime | None = None

    @classmethod
    def now(cls, event_type: str, payload: dict[str, Any] | None) -> ReportedEvent:
        """An event the control plane writes itself, about this moment."""
        return cls(event_type, payload, occurred_at=datetime.now(UTC))


@dataclass(frozen=True)
class AppendedEvents:
    """What ``Storage.attempt_commands.append_events`` stored, and whether to stop.

    ``event_ids`` are the stored events' ids in the order given.
    ``cancel_requested`` is the job's flag as the append's own transaction
    read it: a runner uploads its events every few hundred milliseconds
    while a turn's output flows, so the answer brings an owner's Stop well
    before the next heartbeat does.
    """

    event_ids: list[int]
    cancel_requested: bool


#: Where a conversation stands, read from its newest turns.
ConversationState = Literal["queued", "running", "idle", "failed"]
#: Who asked for a turn: a person, or the conversation's goal.
TurnSource = Literal["human", "goal"]
#: An attempt as its fence names it: its job, its id and its lease generation.
AttemptFence = tuple[str, int, int]
#: Every outcome of ``Storage.attempt_commands.record_attempt_turn_summary``.
#: ``stored`` and ``duplicate`` are success -- a retried post is the same
#: snapshot said twice. ``conflict`` is a protocol violation that retrying
#: cannot fix, and ``lease_lost`` is the fence every worker write shares: stop
#: immediately.
TurnSummaryWrite = Literal["stored", "duplicate", "conflict", "lease_lost"]


class JobRow(TypedDict):
    """One turn as storage reads it: the job's own columns, its conversation's and its goal's."""

    id: str
    thread_id: str
    parent_job_id: str | None
    turn_no: int
    native_turn_no: int | None
    user_id: str
    repo: str | None
    project_id: str | None
    project_name: str | None
    thread_repositories: list[dict[str, Any]]
    base_sha: str | None
    task_prompt: str
    title: str | None
    title_source: str | None
    environment_binding_id: str | None
    runtime: str
    model: str
    model_connection_id: str | None
    #: The text of an :class:`~cloud_agent.domain.execution_profiles.ExecutionProfile`.
    execution_profile: str
    reasoning_effort: str | None
    state: str
    conversation_state: ConversationState
    #: The turn runs, and waits for its owner to sign in to its agent.
    waiting_for_sign_in: bool
    cancel_requested: bool
    terminal_resume_pending: bool
    current_attempt_id: int | None
    published_pr_url: str | None
    detail: str | None
    revision: int
    thread_revision: int
    metadata: Any
    skills: Any
    attachments: Any
    plugins: Any
    fork_source_job_id: str | None
    turn_source: TurnSource
    goal_round: int | None
    goal_round_kind: str | None
    round_goal_revision: int | None
    goal_id: str | None
    goal_report_parse: GoalReportParse | None
    goal_report_outcome: GoalReportOutcome | None
    goal_report_reason: str | None
    goal_report_detail: str | None
    files_point: str | None
    files_point_reason: str | None
    input_seq_at_create: int
    thread_user_input_seq: int
    goal: dict[str, Any] | None
    mcp_bindings: Any
    created_at: datetime
    updated_at: datetime
    pinned_at: datetime | None
    archived_at: datetime | None
    deleted_at: datetime | None
    thread_sandbox: Any


class ClaimRow(JobRow):
    """A claimed turn as the runner receives it: the job and the attempt that now holds it."""

    attempt_id: int
    attempt_no: int
    #: How often the turn went back because its sandbox manager was away, and how long ago first.
    unserved_attempts: int
    unserved_seconds: float
    lease_generation: int
    sandbox_runtime: str | None
    sandbox_image_digest: str | None
    runtime_version: str | None


# ``cancel_requested`` is a flag beside ``state``: the heartbeat response delivers it, and the
# worker makes the fenced transition to ``cancelled``.
QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
TERMINAL_STATES = (SUCCEEDED, FAILED, CANCELLED)

#: The state a new turn is created in; a Fork's copies start in their source turns' terminal states.
INITIAL_STATE = QUEUED

#: The states the store's writes can move a turn to. ``test_job_state_transitions.py`` requires it
#: to be exactly what the SQL statements can do.
JOB_STATE_TRANSITIONS: Mapping[str, frozenset[str]] = {
    QUEUED: frozenset({RUNNING, FAILED, CANCELLED}),
    RUNNING: frozenset({QUEUED, SUCCEEDED, FAILED, CANCELLED}),
    SUCCEEDED: frozenset(),
    FAILED: frozenset(),
    CANCELLED: frozenset(),
}


# What tells why the platform gave up an attempt from before that was in its row.
EVENT_ATTEMPT_ABORTED = "attempt_aborted"

# The platform gave up before the agent started, so it does not count toward the retry budget.
ATTEMPT_ABORTED = "aborted"

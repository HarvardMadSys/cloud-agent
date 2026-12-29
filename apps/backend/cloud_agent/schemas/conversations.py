"""Conversation listings, project summaries, and thread management responses."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from cloud_agent.domain.read_receipts import READ_RECEIPT_BATCH_SIZE
from cloud_agent.schemas.jobs import (
    AgentJobResponse,
)
from cloud_agent.schemas.messages import (
    AgentThreadMessageResponse,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.schemas.projects import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    ProjectRepositoryView,
    ThreadRepositoryView,
)

AgentSessionState = Literal[
    "running", "queued", "idle", "needs_review", "done", "failed", "cancelled"
]


class AgentForkRequest(BaseModel):
    """What a Fork is for; the body may be left out for an ordinary Fork."""

    #: The owner's lists leave a side chat out; archiving or deleting its source does the same to it.
    side_chat: bool = False
    #: An Edit & rewind: the copy is titled "(rewind to run N)", not
    #: "(fork of run N)", so the two do not look alike in the task list.
    rewind: bool = False
    workspace: Literal["own", "shared"] = Field(
        # What a page that was open before there were copies says of its Fork.
        "shared",
        description="``own`` gives the new chat a copy of the files, as they were after the forked "
        "turn if they were saved then. ``shared`` lets it work on the same files as its source, "
        "as a side chat always does.",
    )


class AgentForkResponse(AgentJobResponse):
    """The new chat's last turn, and which files the chat has."""

    fork_files: Literal["then", "now"] | None = Field(
        None,
        description="A copy of the files as they were saved before the turn after the forked one "
        "(``then``), or as they were when the Fork was made (``now``). Null when the chat shares "
        "its source's files.",
    )


class AgentSessionResponse(BaseModel):
    """One conversation with its stable title and latest turn."""

    thread_id: str
    title: str
    archived_at: str | None = None
    job: AgentJobResponse
    can_delete: bool


class AgentSessionProjectCount(BaseModel):
    """A project facet after archive, title and state filters, before repo."""

    #: Null is the temporary workspaces unless ``project_id`` names a named project.
    repo: str | None
    project_id: str | None = Field(None, exclude_if=lambda value: value is None)
    project_name: str | None = Field(None, exclude_if=lambda value: value is None)
    count: int


class AgentSessionListResponse(BaseModel):
    """A cursor page of conversations, with optional complete filtered counts."""

    sessions: list[AgentSessionResponse]
    total: int | None
    next_cursor: str | None = None
    projects: list[AgentSessionProjectCount] | None


class AgentSessionSelection(BaseModel):
    """An explicit bounded snapshot of conversations selected by their owner."""

    thread_ids: list[str] = Field(..., min_length=1, max_length=1000)

    @field_validator("thread_ids")
    @classmethod
    def validate_thread_ids(cls, values: list[str]) -> list[str]:
        """Reject ambiguous selections and invalid database text values."""
        if any(not value or len(value) > 128 or "\x00" in value for value in values):
            raise ValueError("thread ids must contain between 1 and 128 valid characters")
        if len(values) != len(set(values)):
            raise ValueError("thread ids must be unique")
        return values


class AgentSessionArchiveRequest(AgentSessionSelection):
    """Set archive state for every selected conversation atomically."""

    archived: bool


class AgentSessionDeleteResponse(BaseModel):
    """Conversations permanently removed from owner-visible history."""

    thread_ids: list[str]


class AgentNotificationJob(BaseModel):
    """The small job state needed for completion and question notices."""

    id: str
    thread_id: str
    title: str
    thread_revision: int
    repo: str | None
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    current_attempt_id: int | None = None
    turn_no: int
    revision: int
    cancel_requested: bool
    finished_at: str | None = None
    updated_at: str | None = None


class AgentNotificationThread(BaseModel):
    """A changed title for a conversation still visible to its owner."""

    id: str
    title: str
    revision: int


class AgentNotificationStateResponse(BaseModel):
    """An active-job bootstrap page or durable owner-change page."""

    mode: Literal["snapshot", "delta"]
    jobs: list[AgentNotificationJob] = Field(default_factory=list)
    threads: list[AgentNotificationThread] = Field(default_factory=list)
    deleted_job_ids: list[str] = Field(default_factory=list)
    deleted_thread_ids: list[str] = Field(default_factory=list)
    observed_at: str
    next_cursor: str | None = None
    change_cursor: str | None = None
    reset_required: bool = False


class AgentConversation(BaseModel):
    """One conversation, with its canonical title and latest run."""

    job: AgentJobResponse
    title: str
    archived: bool
    last_activity_at: str | None = None
    #: The conversation a Fork or an Edit & rewind was copied from, while its
    #: owner still has it; null for a conversation that is not a copy.
    forked_from_thread_id: str | None = None


class AgentConversationListResponse(BaseModel):
    """A searchable page of conversations owned by the caller."""

    conversations: list[AgentConversation]
    next_cursor: str | None = None


class AgentReadReceiptInput(BaseModel):
    """The exact completion displayed by a client, never an implicit latest turn."""

    job_id: str = Field(..., min_length=1, max_length=128, pattern=r"^[^\x00]+$")
    attempt_id: int | None = Field(..., ge=1, le=9007199254740991)


class AgentReadReceipt(AgentReadReceiptInput):
    """Canonical owner-scoped conversation and turn identity for a receipt."""

    thread_id: str
    turn_no: int


class AgentReadReceiptsRequest(BaseModel):
    """A bounded batch, also used to import existing browser receipts."""

    receipts: list[AgentReadReceiptInput] = Field(
        ..., min_length=1, max_length=READ_RECEIPT_BATCH_SIZE
    )


class AgentReadReceiptsResponse(BaseModel):
    """Cloud progress and its owner, so a stale tab can detect account changes."""

    user_id: str
    receipts: list[AgentReadReceipt]
    next_cursor: str | None = None
    sync_cursor: str | None = Field(
        default=None, description="GET checkpoint for the next incremental poll; null on POST."
    )


class AgentProject(BaseModel):
    """One repo or named project the caller works in, summarized for the task tree."""

    #: Null groups the temporary workspaces unless ``project_id`` is set.
    repo: str | None
    project_id: str | None = None
    project_name: str | None = None
    project_revision: int | None = None
    repositories: list[ProjectRepositoryView] = Field(default_factory=list)
    # Conversations, not turns.
    task_count: int
    # Non-terminal jobs.
    active_count: int
    last_activity_at: str | None = None
    pinned_at: str | None = None
    # Opaque invalidation token, not a permission or pagination cursor.
    refresh_token: str | None = None
    membership_token: str | None = None


class AgentProjectListResponse(BaseModel):
    """Every project the caller has tasks in, most recently active first."""

    projects: list[AgentProject]


class AgentThreadArchiveResponse(BaseModel):
    """Archive state for the thread containing a requested job."""

    thread_id: str
    archived: bool
    archived_at: str | None = None


class AgentSessionArchiveResponse(BaseModel):
    """Archive state for the complete selected conversation snapshot."""

    sessions: list[AgentThreadArchiveResponse]


class AgentThreadRenameRequest(BaseModel):
    """An owner-selected title for the entire conversation."""

    title: str = Field(..., min_length=1, max_length=160)

    @field_validator("title", mode="before")
    @classmethod
    def trim_title(cls, value: Any) -> Any:
        """Validate the length of the trimmed title, including blank titles."""
        return value.strip() if isinstance(value, str) else value


class AgentThreadRenameResponse(BaseModel):
    """The persisted title for the thread containing a requested job."""

    thread_id: str
    title: str


class AgentThreadPinResponse(BaseModel):
    """Pin state for the thread containing a requested job."""

    thread_id: str
    pinned: bool
    pinned_at: str | None = None


class AgentThreadForkSource(BaseModel):
    """The conversation a Fork, an Edit & rewind or a side chat was copied from."""

    job_id: str
    thread_id: str
    title: str


class AgentThreadResponse(BaseModel):
    """Conversation context and runs for the thread containing a job."""

    thread_id: str
    #: Null for a temporary workspace or a named project.
    repo: str | None
    project_id: str | None = None
    project_name: str | None = None
    repositories: list[ThreadRepositoryView] = Field(default_factory=list)
    title: str
    messages: list[AgentThreadMessageResponse]
    jobs: list[AgentJobResponse]
    #: Independent of which history page is shown.
    current_job_id: str | None = None
    #: Older by default, newer with ``after``.
    next_cursor: str | None = None
    #: Reloads only the mutable tail.
    sync_cursor: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    archived_at: str | None = None
    #: The conversation this one was copied from, while its owner still has it.
    forked_from: AgentThreadForkSource | None = None


class AgentSideChat(BaseModel):
    """One side chat of a conversation. No task list has it."""

    thread_id: str
    #: Its newest turn: the one Stop ends and its page opens on.
    job_id: str
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    #: The start of the first message sent in it; null while none was.
    first_message: str | None
    sandbox_id: str | None
    fork_anchor_job_id: str | None
    last_activity_at: str


class AgentSideChatsResponse(BaseModel):
    """A conversation's side chats, the one last active first."""

    side_chats: list[AgentSideChat]


class AgentThreadStatsResponse(BaseModel):
    """Aggregate numbers for a thread, derived from its stored events.

    Optional fields are ``null``, never ``0``, where the runtime reports no measure.
    """

    thread_id: str
    turns: int
    tool_calls: int
    failed_tool_calls: int
    wall_seconds: float
    model_seconds: float
    tool_seconds: float
    #: Mean time from a turn's first attempt starting to its first completed output, not a token.
    first_output_seconds: float | None = None
    #: Raw: Codex's includes the cache; Claude Code's and pi's do not.
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    #: Codex reports a missing count as ``0``.
    cache_write_tokens: int | None = None
    #: ``None`` when it cannot be split.
    uncached_input_tokens: int | None = None
    #: Cache reads over all input.
    cache_hit_ratio: float | None = None
    output_tokens_per_second: float | None = None
    tokens_source: str

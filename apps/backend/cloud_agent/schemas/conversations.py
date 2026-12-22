"""Conversation listings, project summaries, and thread management responses."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from cloud_agent.domain.read_receipts import READ_RECEIPT_BATCH_SIZE
from cloud_agent.schemas.jobs import (
    AgentJobResponse,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.schemas.messages import (
    AgentThreadMessageResponse,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)

AgentSessionState = Literal[
    "running", "queued", "idle", "needs_review", "done", "failed", "cancelled"
]
AgentSessionDeleteBlockReason = Literal["fork_in_progress"]


class AgentForkRequest(BaseModel):
    """What a Fork is for; the body may be left out for an ordinary Fork."""

    #: A side chat of the source's conversation: the owner's lists leave it
    #: out, and archiving or deleting that conversation does the same to it.
    side_chat: bool = False


class AgentSessionResponse(BaseModel):
    """One conversation with its stable title and latest turn."""

    thread_id: str
    title: str
    archived_at: str | None = None
    job: AgentJobResponse
    can_delete: bool
    delete_block_reason: AgentSessionDeleteBlockReason | None = None


class AgentSessionProjectCount(BaseModel):
    """A project facet after archive, title and state filters, before repo."""

    #: Null is the temporary workspaces: conversations with no repository.
    repo: str | None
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
    """One repo the caller has run tasks in, summarized for the task tree."""

    #: Null groups the caller's temporary workspaces, which have no repository.
    repo: str | None
    # Conversations, not turns — the sidebar shows one row per conversation.
    task_count: int
    # Non-terminal jobs, so a collapsed project can still show live work.
    active_count: int
    last_activity_at: str | None = None
    pinned_count: int = 0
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

    #: The source's turn the copy was made at; its address opens that conversation.
    job_id: str
    thread_id: str
    #: The source conversation's title as it is now, not as it was when copied.
    title: str


class AgentThreadResponse(BaseModel):
    """Conversation context and runs for the thread containing a job."""

    thread_id: str
    #: Null for a temporary workspace.
    repo: str | None
    title: str
    messages: list[AgentThreadMessageResponse]
    jobs: list[AgentJobResponse]
    #: Latest turn identity does not depend on which history page is shown.
    current_job_id: str | None = None
    #: Continue in the requested direction (older by default, newer with after).
    next_cursor: str | None = None
    #: Reload only the mutable tail; retain already loaded older pages.
    sync_cursor: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    archived_at: str | None = None
    #: Where this conversation was copied from, while its owner still has the
    #: source; null for a conversation that is not a copy.
    forked_from: AgentThreadForkSource | None = None


class AgentThreadStatsResponse(BaseModel):
    """Aggregate numbers for a thread, derived from its stored events.

    Optional fields are ``null`` when the thread's runtime does not report
    the underlying measure — never ``0``, which a reader would take as a
    measured fact. ``timing_source`` and ``tokens_source`` tell a client how
    much to trust the rest, so the UI can label what it renders.
    """

    thread_id: str
    turns: int
    tool_calls: int
    failed_tool_calls: int
    wall_seconds: float
    model_seconds: float
    tool_seconds: float
    #: Mean time from a turn's first attempt starting to its first completed
    #: output event, sandbox and CLI startup included. Not time to first token,
    #: which nothing on the platform measures.
    first_output_seconds: float | None = None
    #: The runtime's raw input counter. Codex's includes the cache; Claude
    #: Code's and pi's do not.
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    #: Codex reports a missing count as ``0``.
    cache_write_tokens: int | None = None
    #: Input not reported as a cache read or write; ``None`` when it cannot be
    #: split.
    uncached_input_tokens: int | None = None
    #: Cache reads over all input; ``None`` when ``uncached_input_tokens`` is.
    cache_hit_ratio: float | None = None
    output_tokens_per_second: float | None = None
    tokens_source: str
    timing_source: str

"""Metadata-only conversation projections and scoped admin pagination."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from cloud_agent.domain.cursors import cursor_scope
from cloud_agent.schemas.admin_observability import AdminRun, AdminTurnWait, RunFilters
from cloud_agent_shared.storable_fields import DbInteger


class AdminConversation(BaseModel):
    """A conversation identity, with current state separate from turn results."""

    thread_id: str
    title: str | None = None
    user_id: str
    #: Null for a temporary workspace and for a chat of a project.
    repo: str | None
    project_name: str | None = Field(
        default=None, description="The project the chat works in; null outside of one."
    )
    project_repositories: list[str] = Field(
        default_factory=list, description="The project's repositories, as the chat has them."
    )
    created_at: datetime
    last_activity_at: datetime
    archived_at: datetime | None = None
    deleted_at: datetime | None = None
    state: str
    turn_count: int
    latest_job_id: str
    latest_turn_no: int
    latest_turn_state: str
    latest_runtime: str
    latest_model: str


class AdminConversationMatch(AdminConversation):
    """A distinct conversation containing turns in the selected run cohort."""

    last_matching_turn_at: datetime


class AdminConversationList(BaseModel):
    """Conversations ordered by their newest matching turn, then identity."""

    conversations: list[AdminConversationMatch]
    since: datetime
    until: datetime
    next_cursor: str | None = None


class ConversationCursor(BaseModel):
    """A creation-time boundary tied to one conversation selection."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    scope: str
    since: AwareDatetime
    until: AwareDatetime
    created_at: AwareDatetime
    thread_id: str = Field(min_length=1, max_length=256)


class ConversationTurnsCursor(BaseModel):
    """Page backwards through a conversation without mixing filter contexts."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    scope: str
    before_turn_no: DbInteger = Field(ge=1)


class AdminConversationTurn(AdminRun):
    """One turn, including whether it matches the originating usage selection."""

    matches_filters: bool
    fork_source_job_id: str | None = None


class AdminConversationDetail(BaseModel):
    """Conversation metadata and a bounded page of turns, newest first."""

    conversation: AdminConversation
    turns: list[AdminConversationTurn]
    next_cursor: str | None = None
    wait: AdminTurnWait | None = Field(
        default=None,
        description="Why the newest turn has not begun, as its own page says it. Null when it does "
        "not wait, and on every page of turns but the first.",
    )


def turns_scope(
    thread_id: str, filters: RunFilters, since: datetime | None, until: datetime | None
) -> str:
    """Bind turn pagination to its conversation and optional originating cohort."""
    return cursor_scope(
        [
            "conversation-turns",
            thread_id,
            filters.model_dump(),
            since.isoformat() if since else None,
            until.isoformat() if until else None,
        ]
    )

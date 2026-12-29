"""An owner's conversations compared by what their model requests carried.

Each conversation with runs created in the range (UTC days, Fork copies left out) is summed from
what its attempts add up to (:class:`~cloud_agent.domain.carried_context.AttemptContext`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.usage_sums import AdminUsageAggregate  # noqa: TC001 — as above.

ContextSort = Literal["recent", "peak", "compactions", "requests"]


@dataclass(frozen=True)
class InsightsFilters:
    """What narrows the list: a search of titles and repositories, one project, one UTC day.

    At most one of ``repo``, ``project_id`` (a named project) and ``temporary`` (conversations
    with neither) is set.
    """

    q: str = ""
    repo: str | None = None
    temporary: bool = False
    project_id: str | None = None
    day_since: datetime | None = None
    day_until: datetime | None = None


class ContextRange(NamedTuple):
    """Whose conversations are compared, and the runs that count."""

    user_id: str
    since: datetime
    until: datetime
    filters: InsightsFilters


class RankingPlace(NamedTuple):
    """The last conversation of a page, which the next one goes on from."""

    number: int
    at: datetime
    thread_id: str


#: Categories of recorded texts, in the order a chart stacks them. The owner's prompts and what the
#: platform wrapped them in are apart from what a CLI told of the like.
RecordedCategory = Literal[
    "turn_prompts",
    "platform_context",
    "user_messages",
    "assistant",
    "reasoning",
    "tool_calls",
    "tool_results",
    "compaction_summary",
    "injected",
    "skills",
]


class RecordedShare(BaseModel):
    """The recorded texts of one category, estimated in tokens."""

    model_config = ConfigDict(extra="forbid")

    key: RecordedCategory
    tokens: int = Field(ge=0)


class RecordedComposition(BaseModel):
    """What the last attempts of the turns recorded, each text once, by category.

    An estimate from characters. CLI system prompts and tool definitions were never stored.
    """

    model_config = ConfigDict(extra="forbid")

    categories: list[RecordedShare]
    total_tokens: int = Field(ge=0)
    turns: int = Field(ge=0)
    #: Turns with a text that was cut when it was stored, so that it counts for too little.
    turns_truncated: int = Field(ge=0)


class ContextComposition(BaseModel):
    """What one or more conversations recorded."""

    model_config = ConfigDict(extra="forbid")

    recorded: RecordedComposition


class ContextActivityDay(BaseModel):
    """One UTC day's activity among the matching runs."""

    model_config = ConfigDict(extra="forbid")

    day: date
    turns: int = Field(ge=0)
    conversations: int = Field(ge=0)
    main_requests: int = Field(ge=0)
    compactions: int = Field(ge=0)
    peak_prompt_tokens: int | None = None
    #: The day's requests' reported input summed: exposure, never a context size.
    prompt_tokens: int = Field(default=0, ge=0)


class ContextProject(BaseModel):
    """One project of the matching runs: a repository, a named project, or temporary workspaces.

    Temporary workspaces have neither a ``repo`` nor a ``project_id``.
    """

    model_config = ConfigDict(extra="forbid")

    repo: str | None = None
    project_id: str | None = None
    project_name: str | None = None
    conversations: int = Field(ge=0)
    turns: int = Field(ge=0)
    main_requests: int = Field(ge=0)
    compactions: int = Field(ge=0)
    peak_prompt_tokens: int | None = None
    last_turn_at: datetime


class ConversationContext(BaseModel):
    """What one conversation's requests carried in its runs in the range."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    title: str | None = None
    repo: str | None = None
    archived: bool = False
    latest_job_id: str
    turns: int = Field(ge=0)
    last_turn_at: datetime
    runtimes: list[str]
    models: list[str]
    attempts: int = Field(ge=0)
    main_requests: int = Field(ge=0)
    subagent_requests: int = Field(ge=0)
    peak_prompt_tokens: int | None = None
    latest_prompt_tokens: int | None = None
    context_window: int | None = None
    compactions: int = Field(ge=0)
    usage: AdminUsageAggregate | None = None
    composition: ContextComposition | None = None


class ContextInsightsSummary(BaseModel):
    """Totals over every conversation in the range, not only this page."""

    model_config = ConfigDict(extra="forbid")

    conversations: int = Field(ge=0)
    conversations_observed: int = Field(ge=0)
    turns: int = Field(default=0, ge=0)
    main_requests: int = Field(ge=0)
    subagent_requests: int = Field(ge=0)
    compactions: int = Field(ge=0)
    peak_prompt_tokens: int | None = None
    #: Runs in the range whose conversation was deleted: counted in usage, not listed here.
    deleted_conversation_runs: int = Field(ge=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextRanking:
    """A page of the conversations in a range, and what all of them add up to."""

    conversations: list[ConversationContext]
    #: Where the next page goes on, or None if this is the last.
    following: RankingPlace | None
    summary: ContextInsightsSummary
    #: These three on the first page only. Every UTC day with a matching run, oldest first, the day
    #: filter aside.
    activity: list[ContextActivityDay] | None = None
    #: Every project of the matching runs, the project filter aside.
    projects: list[ContextProject] | None = None
    composition: ContextComposition | None = None

"""An owner's conversations compared by their context profiles.

Each conversation with runs created in the range (UTC days, Fork copies left out) is summarized from
its attempts' stored profiles. Profiles are derived lazily: a read derives a bounded number of
missing ones and says how many remain.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.context_profile import CONTENT_CATEGORIES
from cloud_agent.domain.cursors import cursor_scope
from cloud_agent.domain.usage_sums import AdminUsageAggregate  # noqa: TC001
from cloud_agent.usage.usage_range import UsageRange  # noqa: TC001

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

ContextSort = Literal["recent", "peak", "compactions", "requests"]

DEFAULT_CONTEXT_PAGE = 25
MAX_CONTEXT_PAGE = 50
#: Attempts one page read may profile before answering, and the events it may read doing so; an
#: attempt it starts is always finished. Few, because the page waits for them: ``workers/
#: attempt_summaries.py`` profiles ended attempts ahead, and the page asks again for the rest.
REFRESH_ATTEMPTS_PER_READ = 40
REFRESH_EVENTS_PER_READ = 4_000
PENDING_COUNT_CAP = 10_000


MAX_SEARCH_CHARS = 200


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

    def params(self, *, day: bool = True, project: bool = True) -> list[Any]:
        """The statement parameters, in the order the runs selection reads them."""
        values: list[Any] = [
            self.q,
            self.repo if project else None,
            self.temporary if project else False,
            self.project_id if project else None,
        ]
        return [*values, self.day_since, self.day_until] if day else values

    def scope(self) -> list[Any]:
        """What a cursor is bound to, beyond the sort and range."""
        day = self.day_since and self.day_since.isoformat()
        return [self.q, self.repo, self.temporary, self.project_id, day]


def context_cursor_scope(sort: ContextSort, preset: str | None, filters: InsightsFilters) -> str:
    """Bind a cursor to the list it continues: its sort, range and filters."""
    return cursor_scope(["owner-context-insights", sort, preset, *filters.scope()])


#: Recorded-content categories, in the order a chart stacks them.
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
RECORDED_CATEGORIES: tuple[RecordedCategory, ...] = (
    "turn_prompts",
    "platform_context",
    *CONTENT_CATEGORIES,
)
#: The composition row's column of the categories not named alike.
_ROW_COLUMN: dict[str, str] = {
    "turn_prompts": "prompt_tokens",
    "platform_context": "platform_tokens",
}


class RecordedShare(BaseModel):
    """One category's recorded content, estimated in tokens."""

    model_config = ConfigDict(extra="forbid")

    key: RecordedCategory
    tokens: int = Field(ge=0)


class RecordedComposition(BaseModel):
    """What the turns' kept attempts recorded, each stored item once, by category.

    An estimate from characters. CLI system prompts and tool definitions were never stored.
    """

    model_config = ConfigDict(extra="forbid")

    categories: list[RecordedShare]
    total_tokens: int = Field(ge=0)
    turns: int = Field(ge=0)
    #: Turns whose kept attempt has a current profile, or stored nothing to read.
    turns_profiled: int = Field(ge=0)
    #: Turns with a stored item clipped when recorded (undercounted).
    turns_truncated: int = Field(ge=0)


class ContextComposition(BaseModel):
    """One or more conversations' recorded content."""

    model_config = ConfigDict(extra="forbid")

    recorded: RecordedComposition


def _int(row: Mapping[str, Any], key: str) -> int:
    value = row.get(key)
    return int(value) if value is not None else 0


def compose(rows: Iterable[Mapping[str, Any]]) -> ContextComposition:
    """Sum per-conversation composition rows."""
    rows = list(rows)
    shares = {
        key: sum(_int(row, _ROW_COLUMN.get(key, key)) for row in rows)
        for key in RECORDED_CATEGORIES
    }
    return ContextComposition(
        recorded=RecordedComposition(
            categories=[
                RecordedShare(key=key, tokens=tokens) for key, tokens in shares.items() if tokens
            ],
            total_tokens=sum(shares.values()),
            turns=sum(_int(row, "turns") for row in rows),
            turns_profiled=sum(_int(row, "turns_profiled") for row in rows),
            turns_truncated=sum(_int(row, "turns_truncated") for row in rows),
        ),
    )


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
    """One conversation's context profile over its runs in the range."""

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
    attempts_profiled: int = Field(ge=0)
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


class ContextProfiling(BaseModel):
    """How complete the profiles behind this page are."""

    model_config = ConfigDict(extra="forbid")

    pending_attempts: int = Field(ge=0)
    #: ``pending_attempts`` stopped counting at its cap.
    pending_capped: bool = False
    complete: bool


class ContextInsightsPage(BaseModel):
    """A page of the owner's conversations, ranked by one context measure."""

    model_config = ConfigDict(extra="forbid")

    period: UsageRange
    generated_at: datetime
    summary: ContextInsightsSummary
    profiling: ContextProfiling
    conversations: list[ConversationContext]
    next_cursor: str | None = None
    #: These three on the first page only. Every UTC day of the range with a matching run, oldest
    #: first, the day filter aside.
    activity: list[ContextActivityDay] | None = None
    #: Every project of the matching runs, the project filter aside.
    projects: list[ContextProject] | None = None
    composition: ContextComposition | None = None


class ContextInsightsCursor(BaseModel):
    """Continue a ranking after its previous page's last conversation."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    scope: str
    since: datetime
    until: datetime
    number: int
    at: datetime
    thread_id: str = Field(min_length=1, max_length=256)

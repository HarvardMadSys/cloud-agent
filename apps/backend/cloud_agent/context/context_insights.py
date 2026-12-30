"""The page that compares an owner's conversations, and the cursor that continues it."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.context_insights import (  # noqa: TC001 — as above.
    ContextActivityDay,
    ContextComposition,
    ContextInsightsSummary,
    ContextProject,
    ContextSort,
    ConversationContext,
    InsightsFilters,
)
from cloud_agent.domain.cursors import cursor_scope
from cloud_agent.usage.usage_range import UsageRange  # noqa: TC001 — as above.

DEFAULT_CONTEXT_PAGE = 25
MAX_CONTEXT_PAGE = 50
MAX_SEARCH_CHARS = 200


def context_cursor_scope(sort: ContextSort, preset: str | None, filters: InsightsFilters) -> str:
    """Bind a cursor to the list it continues: its sort, range and filters."""
    day = filters.day_since and filters.day_since.isoformat()
    chosen = [filters.q, filters.repo, filters.temporary, filters.project_id, day]
    return cursor_scope(["owner-context-insights", sort, preset, *chosen])


class ContextInsightsPage(BaseModel):
    """A page of the owner's conversations, ranked by one context measure."""

    model_config = ConfigDict(extra="forbid")

    period: UsageRange
    generated_at: datetime
    summary: ContextInsightsSummary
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

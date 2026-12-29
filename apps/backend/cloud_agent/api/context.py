"""Context reads: one conversation's Context view, and the Usage page's insights."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._project_filter import (  # noqa: TC001 — FastAPI resolves annotations at runtime.
    ProjectIdFilter,
    TemporaryFilter,
)
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.owner_usage import resolve_period, usage_unavailable
from cloud_agent.context.command_executions import (
    DEFAULT_COMMAND_PAGE,
    MAX_COMMAND_PAGE,
    MAX_COMMAND_SEARCH,
    CommandExecutions,
)
from cloud_agent.context.context_dna import MAX_DNA_REQUESTS, DnaBands, window_bands
from cloud_agent.context.context_insights import (
    DEFAULT_CONTEXT_PAGE,
    MAX_CONTEXT_PAGE,
    MAX_SEARCH_CHARS,
    ContextInsightsCursor,
    ContextInsightsPage,
    context_cursor_scope,
)
from cloud_agent.context.context_request import (
    MAX_REQUEST_ENTRIES,
    RequestComposition,
    assemble_request,
)
from cloud_agent.context.context_timing import ThreadTiming, assemble_timing
from cloud_agent.context.context_view import (
    MAX_VIEW_POINTS,
    ThreadContextView,
    assemble_thread_context,
)
from cloud_agent.domain.command_executions import (  # noqa: TC001 — FastAPI resolves annotations at runtime.
    CommandFilter,
    CommandSort,
)
from cloud_agent.domain.context_insights import (
    ContextRange,
    ContextSort,
    InsightsFilters,
    RankingPlace,
)
from cloud_agent.domain.conversation_context import Side  # noqa: TC001 — as above.
from cloud_agent.domain.cursors import decode_cursor, encode_cursor
from cloud_agent.domain.span_ids import read_span_id
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.admin_queries import UsageQueryUnavailable, UsageSelection
from cloud_agent.usage.usage_range import RangePreset  # noqa: TC001 — FastAPI resolves it.
from cloud_agent_shared.storable_fields import DbBigint

if TYPE_CHECKING:
    from cloud_agent.ports import (
        CommandExecutionQueries,
        ContextInsights,
        ConversationContexts,
        OwnerUsageQueries,
    )
    from cloud_agent.ports.admin_queries import AdminUsageQueries

logger = get_logger(__name__)


class _ContextStorage(Protocol):
    """The capabilities these reads reach for; every call names the owner."""

    conversation_contexts: ConversationContexts
    context_insights: ContextInsights
    command_executions: CommandExecutionQueries
    owner_usage: OwnerUsageQueries
    admin_usage: AdminUsageQueries


def _no_store(response: Response) -> None:
    """An owner's context must not outlive the read."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/v1/agent", tags=["context"], dependencies=[Depends(_no_store)])


@router.get("/jobs/{job_id}/thread/context", response_model=ThreadContextView)
async def get_thread_context(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ContextStorage | None = Depends(get_storage),
) -> ThreadContextView:
    """The Context view of the caller's conversation holding ``job_id``."""
    context_store: _ContextStorage = require_store(store)
    overview = await context_store.conversation_contexts.overview(
        job_id, user_id=user["user_id"], newest=MAX_VIEW_POINTS
    )
    if overview is None:
        raise _not_found(job_id)
    # Off the event loop: it is read every 5 s, and a long conversation takes tens of milliseconds.
    return await asyncio.to_thread(
        assemble_thread_context, overview, generated_at=datetime.now(UTC)
    )


@router.get("/jobs/{job_id}/thread/context/timing", response_model=ThreadTiming)
async def get_thread_context_timing(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ContextStorage | None = Depends(get_storage),
) -> ThreadTiming:
    """Where the caller's conversation's execution time went."""
    context_store: _ContextStorage = require_store(store)
    attempts = await context_store.conversation_contexts.times(job_id, user_id=user["user_id"])
    if attempts is None:
        raise _not_found(job_id)
    return await asyncio.to_thread(assemble_timing, attempts)


@router.get("/jobs/{job_id}/thread/context/dna", response_model=DnaBands)
async def get_thread_context_dna(
    job_id: str,
    first: Annotated[DbBigint, Query(alias="from", ge=0)],
    last: Annotated[DbBigint, Query(alias="to", ge=0)],
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ContextStorage | None = Depends(get_storage),
) -> DnaBands:
    """The texts that each request from ``from`` to ``to`` carried."""
    if last < first or last - first + 1 > MAX_DNA_REQUESTS:
        raise typed_error(
            422, "invalid_range", f"Ask for 1 to {MAX_DNA_REQUESTS} requests at a time."
        )
    context_store: _ContextStorage = require_store(store)
    carried = await context_store.conversation_contexts.carried(
        job_id, user_id=user["user_id"], first=first, last=last
    )
    if carried is None:
        raise _not_found(job_id)
    return await asyncio.to_thread(window_bands, carried)


@router.get(
    "/jobs/{job_id}/thread/context/commands",
    response_model=CommandExecutions,
)
async def get_thread_context_commands(
    job_id: str,
    filter: CommandFilter = Query(
        "all",
        description="all, failed, slow, or background; says what it means.",
    ),
    sort: CommandSort = Query("latest"),
    q: str = Query(
        "",
        max_length=MAX_COMMAND_SEARCH,
        description="Command text, recorded working directory or parsed program.",
    ),
    program: str | None = Query(
        None, max_length=MAX_COMMAND_SEARCH, description="One parsed program's executions."
    ),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(DEFAULT_COMMAND_PAGE, ge=1, le=MAX_COMMAND_PAGE),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ContextStorage | None = Depends(get_storage),
) -> CommandExecutions:
    """One page of the caller's conversation's command executions."""
    context_store: _ContextStorage = require_store(store)
    try:
        page = await context_store.command_executions.command_executions(
            job_id=job_id,
            user_id=user["user_id"],
            filter=filter,
            sort=sort,
            q=q,
            program=program,
            cursor=cursor,
            limit=limit,
        )
    except ValueError as error:
        raise typed_error(422, "invalid_cursor", str(error)) from None
    if page is None:
        raise _not_found(job_id)
    return CommandExecutions.model_validate(page)


MAX_CONTENT_WINDOW = 20_000


class CarriedContent(BaseModel):
    """A part of a text that a request can carry."""

    model_config = ConfigDict(extra="forbid")

    offset: int = Field(ge=0)
    text: str
    total_chars: int = Field(ge=0)
    #: The text was cut when it was recorded.
    truncated: bool
    next_offset: int | None = None


def _not_found(job_id: str) -> HTTPException:
    return typed_error(404, "not_found", f"No such context for {job_id}")


def _span(job_id: str, span_id: str) -> tuple[int, int]:
    """The attempt and the number that a span's address names."""
    span = read_span_id(span_id)
    if span is None:
        raise _not_found(job_id)
    return span


@router.get("/jobs/{job_id}/thread/context/requests/{span_id}", response_model=RequestComposition)
async def get_request_composition(
    job_id: str,
    span_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ContextStorage | None = Depends(get_storage),
) -> RequestComposition:
    """What the request carried that the span ``span_id`` answered, labelled by kind."""
    context_store: _ContextStorage = require_store(store)
    request = await context_store.conversation_contexts.request(
        job_id,
        user_id=user["user_id"],
        answer=_span(job_id, span_id),
        previews=MAX_REQUEST_ENTRIES,
    )
    if request is None:
        raise _not_found(job_id)
    return await asyncio.to_thread(assemble_request, request)


@router.get("/jobs/{job_id}/thread/context/content/{span_id}/{side}", response_model=CarriedContent)
async def get_carried_content(
    job_id: str,
    span_id: str,
    side: Side,
    offset: int = Query(0, ge=0, le=10_000_000),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ContextStorage | None = Depends(get_storage),
) -> CarriedContent:
    """A part of what went into a span of the caller's conversation, or came out of it."""
    context_store: _ContextStorage = require_store(store)
    found = await context_store.conversation_contexts.text(
        job_id,
        user_id=user["user_id"],
        span=_span(job_id, span_id),
        side=side,
        offset=offset,
        limit=MAX_CONTENT_WINDOW,
    )
    if found is None:
        raise _not_found(job_id)
    end = offset + len(found.text)
    return CarriedContent(
        offset=offset,
        text=found.text,
        total_chars=found.chars,
        truncated=found.cut,
        next_offset=end if end < found.chars else None,
    )


_DAY_OUTSIDE = "The day is outside the selected range."


def _invalid(message: str) -> HTTPException:
    return typed_error(422, "invalid_filter", message)


def _filters(
    q: str | None, repo: str | None, temporary: bool, project_id: str | None, day: date | None
) -> InsightsFilters:
    """The list's filters; a day is bound to the range once it is resolved."""
    if (repo is not None) + temporary + (project_id is not None) > 1:
        raise _invalid("Choose one repository, one project or the temporary workspaces.")
    if repo is not None and not repo.strip():
        raise _invalid("A repository filter needs a repository.")
    if day == date.max:  # No day follows it, to end it at.
        raise _invalid(_DAY_OUTSIDE)
    since = datetime.combine(day, time(), tzinfo=UTC) if day is not None else None
    return InsightsFilters(
        q=(q or "").strip(),
        repo=repo,
        temporary=temporary,
        project_id=project_id,
        day_since=since,
        day_until=since + timedelta(days=1) if since is not None else None,
    )


@router.get("/usage/context", response_model=ContextInsightsPage)
async def read_context_insights(
    period: RangePreset = Query(
        "7d",
        alias="range",
        description="today, 7d, 30d or all, in UTC days; the usage history's own range.",
    ),
    sort: ContextSort = Query("recent"),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(DEFAULT_CONTEXT_PAGE, ge=1, le=MAX_CONTEXT_PAGE),
    q: str | None = Query(
        None,
        max_length=MAX_SEARCH_CHARS,
        description="Title or repository, case-insensitive, over the whole range.",
    ),
    repo: str | None = Query(None, max_length=512, description="One repository's conversations."),
    temporary: TemporaryFilter = False,
    project_id: ProjectIdFilter = None,
    day: date | None = Query(None, description="One UTC day of the range."),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ContextStorage | None = Depends(get_storage),
) -> ContextInsightsPage:
    """A ranked page of the owner's conversations with runs in the range."""
    context_store: _ContextStorage = require_store(store)
    filters = _filters(q, repo, temporary, project_id, day)
    scope = context_cursor_scope(sort, period, filters)
    try:
        after = decode_cursor(cursor, ContextInsightsCursor, scope)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if after is not None:
        resolved = (await resolve_period(context_store, user["user_id"], period)).model_copy(
            update={"since": after.since, "until": after.until}
        )
    else:
        resolved = await resolve_period(context_store, user["user_id"], period)
    if filters.day_since is not None and not (resolved.since <= filters.day_since < resolved.until):
        raise _invalid(_DAY_OUTSIDE)
    ranking = await context_store.context_insights.ranking(
        ContextRange(user["user_id"], resolved.since, resolved.until, filters),
        sort=sort,
        after=None if after is None else RankingPlace(after.number, after.at, after.thread_id),
        limit=limit,
    )
    conversations = ranking.conversations
    if conversations:
        try:
            usage = await context_store.admin_usage.sums(
                UsageSelection(
                    user_id=user["user_id"],
                    since=resolved.since,
                    until=resolved.until,
                    thread_ids=[conversation.thread_id for conversation in conversations],
                ),
                by=("thread_id",),
            )
        except UsageQueryUnavailable:
            logger.warning("agent_context_insights_usage_failed")
            raise usage_unavailable() from None
        for conversation in conversations:
            conversation.usage = usage.by["thread_id"].get(conversation.thread_id)
    following = None
    if ranking.following is not None:
        following = encode_cursor(
            ContextInsightsCursor(
                scope=scope,
                since=resolved.since,
                until=resolved.until,
                **ranking.following._asdict(),
            )
        )
    return ContextInsightsPage(
        period=resolved,
        generated_at=datetime.now(UTC),
        summary=ranking.summary,
        conversations=conversations,
        next_cursor=following,
        activity=ranking.activity,
        projects=ranking.projects,
        composition=ranking.composition,
    )

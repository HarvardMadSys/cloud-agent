"""One conversation's context: its requests, what they carried and what changed between them.

Every number keeps its kind: nothing here calls the latest request the live context or a drop a
compaction. Layout and charts adapt bowenliang123/dsh-context (Apache-2.0, commit
32982aa6aa2c70fbda6b81281de98a72ea625001).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.context_events import (  # Pydantic resolves the models.
    ContextEvent,
    EventCapability,
    assemble_context_events,
    event_capabilities,
)
from cloud_agent.context.context_points import ContextPoint  # noqa: TC001 — as above.
from cloud_agent.domain.carried_context import CATEGORIES, PLATFORM, Category

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.context.context_points import RequestPoints
    from cloud_agent.context.context_prefix import RequestPrefix
    from cloud_agent.context.conversation import ContextMark, ContextTurnRow, Conversation

#: Request points one view returns, the latest; peak, totals and turns still cover every request.
MAX_VIEW_POINTS = 5_000
#: Job states in which the latest turn may still add requests.
_ACTIVE_JOB_STATES = frozenset({"queued", "waiting", "running"})


class LatestContext(BaseModel):
    """The latest observed request, and what is known about it."""

    model_config = ConfigDict(extra="forbid")

    point: ContextPoint
    #: The CLI reported a compaction after this request: the observation is older.
    compacted_after: bool
    turn_active: bool


class ContextTurn(BaseModel):
    """One turn: its state and how many requests its attempts made."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    turn_no: int
    state: str
    requests: int = Field(default=0, ge=0)


class RecordedShare(BaseModel):
    """The recorded content of one category, estimated."""

    model_config = ConfigDict(extra="forbid")

    key: str
    tokens: int = Field(ge=0)
    items: int = Field(ge=0)


class RecordedContent(BaseModel):
    """The conversation's recorded content, each stored item once, in its turns' kept attempts."""

    model_config = ConfigDict(extra="forbid")

    #: Ahead of the stored content, the system prompt and tool schemas (items: its tools) that the
    #: latest measured turn's agent sent.
    shares: list[RecordedShare]
    total_tokens: int = Field(ge=0)
    #: Every request carries these too, but nothing measured them.
    not_recorded: list[str]
    turns: int = Field(ge=0)
    #: An item was cut when it was stored, so it counts for too little.
    truncated: bool = False


class ThreadContextView(BaseModel):
    """The Context view of one conversation."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    generated_at: datetime
    latest: LatestContext | None = None
    peak: ContextPoint | None = None
    turns: list[ContextTurn]
    #: The order of every point's ``categories``.
    category_keys: list[Category] = Field(default_factory=lambda: list(CATEGORIES))
    #: The newest, and how many there are in all.
    requests: list[ContextPoint]
    main_requests: int = Field(ge=0)
    subagent_requests: int = Field(ge=0)
    recorded: RecordedContent
    #: The newest and every compaction, and how many of each kind there are in all.
    events: list[ContextEvent]
    event_counts: dict[str, int]
    events_omitted: int = Field(ge=0)
    event_capabilities: list[EventCapability]


@dataclass(frozen=True, slots=True, kw_only=True)
class ThreadContext:
    """What the view of one conversation is made from, read at one moment."""

    conversation: Conversation
    #: The requests that the view lists, and those of the attempt that has the largest.
    points: RequestPoints
    peak: RequestPoints | None
    marks: Sequence[ContextMark]
    #: What the latest measured turn's agent sent ahead of the conversation.
    prefix: RequestPrefix | None


def assemble_thread_context(read: ThreadContext, *, generated_at: datetime) -> ThreadContextView:
    """Build the Context view. It is CPU work that grows with the conversation."""
    conversation, points = read.conversation, read.points
    total = conversation.requests
    listed = points.points(max(0, total - MAX_VIEW_POINTS), total - 1)
    events, event_counts, events_omitted = assemble_context_events(points, read.marks)
    turns = conversation.turns
    return ThreadContextView(
        thread_id=conversation.thread_id,
        generated_at=generated_at,
        latest=LatestContext(
            point=listed[-1],
            compacted_after=_compacted_since(points),
            turn_active=turns[-1].state in _ACTIVE_JOB_STATES,
        )
        if listed
        else None,
        peak=_largest(read.peak),
        turns=[
            ContextTurn(
                job_id=turn.job_id,
                turn_no=turn.turn_no,
                state=turn.state,
                requests=sum(attempt.totals.requests for attempt in turn.attempts),
            )
            for turn in turns
        ],
        requests=listed,
        main_requests=total,
        subagent_requests=sum(
            attempt.totals.subagent_requests for _, attempt in conversation.attempts
        ),
        recorded=recorded_content(turns, read.prefix),
        events=events,
        event_counts=event_counts,
        events_omitted=events_omitted,
        event_capabilities=event_capabilities(
            list(dict.fromkeys(turn.runtime or "unknown" for turn in turns))
        ),
    )


def _largest(points: RequestPoints | None) -> ContextPoint | None:
    """The first request of the largest reported size."""
    if points is None:
        return None
    indices = range(points.first, points.first + len(points.requests))
    largest = max(indices, key=lambda index: points.prompt(index) or 0)
    [point] = points.points(largest, largest)
    return point


def _compacted_since(points: RequestPoints) -> bool:
    """Whether there was a compaction after the last request."""
    latest = points.requests[-1]
    attempts = points.conversation.attempts[points.conversation.places[latest.attempt_id] :]
    return sum(attempt.totals.compactions for _, attempt in attempts) > latest.compactions


def recorded_content(
    turns: Sequence[ContextTurnRow], prefix: RequestPrefix | None
) -> RecordedContent:
    """What the last attempts of the turns recorded. A fork's copied turns belong to its source."""
    turns = [turn for turn in turns if not turn.copied]
    kept = [turn.attempts[-1].totals for turn in turns if turn.attempts]
    prompts = [turn.prompt_tokens for turn in turns if turn.prompt_tokens]
    sums = {category: [0, 0] for category in CATEGORIES}
    sums["user"] = [sum(prompts), len(prompts)]
    for totals in kept:
        for key, share in totals.recorded.items():
            known = sums[key.removeprefix(PLATFORM)]
            known[0] += share.tokens
            known[1] += share.items
    measured = (
        {}
        if prefix is None
        else {
            "system_prompt": [prefix.system_tokens, prefix.system_parts],
            "tool_schemas": [prefix.tool_tokens, prefix.tool_count],
        }
    )
    shares = [
        RecordedShare(key=key, tokens=tokens, items=items)
        for key, (tokens, items) in (measured | sums).items()
        if tokens
    ]
    return RecordedContent(
        shares=shares,
        total_tokens=sum(share.tokens for share in shares),
        not_recorded=[key for key in ("system_prompt", "tool_schemas") if key not in measured],
        turns=len(turns),
        truncated=any(totals.texts_cut for totals in kept),
    )

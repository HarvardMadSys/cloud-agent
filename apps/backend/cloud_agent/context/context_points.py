"""The model requests of a conversation as its Context view lists them."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.attempt_totals import uncached_input

if TYPE_CHECKING:
    from cloud_agent.domain.conversation_context import Requests


class ContextPoint(BaseModel):
    """One model request of the conversation's own agent."""

    model_config = ConfigDict(extra="forbid")

    #: Its place among all the requests of the conversation, from 0.
    index: int = Field(ge=0)
    job_id: str
    turn_no: int
    #: The answer to it.
    span_id: str
    at: datetime | None = None
    #: The request's whole input; None when the endpoint reported no size.
    prompt_tokens: int | None = Field(default=None, ge=0)
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    uncached_input_tokens: int | None = None
    output_tokens: int | None = None
    context_window: int | None = None
    model: str | None = None
    #: Change from the previous request of the conversation; None for the first, and where
    #: either size was not reported.
    delta_tokens: int | None = None
    #: A reported compaction lies between the previous request and this one.
    after_compaction: bool = False
    #: Recorded content that this request carried by ``category_keys`` (estimate).
    categories: list[int]
    #: From its answer's start to that of the next request in the same attempt, or to the last
    #: thing the attempt recorded.
    step_ms: int | None = None


def context_point(requests: Requests, index: int) -> ContextPoint:
    """The request at ``index``. The one before it must be among ``requests`` too, if there is one."""
    request, before = requests[index], requests.get(index - 1)
    conversation = requests.conversation
    turn, attempt = conversation.attempts[conversation.places[request.attempt_id]]
    facts = request.facts
    size = facts.get("prompt_tokens")
    last_size = before.facts.get("prompt_tokens") if before is not None else None
    return ContextPoint(
        index=index,
        job_id=turn.job_id,
        turn_no=turn.turn_no,
        span_id=request.span_id,
        at=request.at,
        prompt_tokens=size,
        cache_read_tokens=facts.get("cache_read_tokens"),
        cache_write_tokens=facts.get("cache_write_tokens"),
        uncached_input_tokens=uncached_input(facts),
        output_tokens=facts.get("output_tokens"),
        context_window=facts.get("context_window") or attempt.totals.context_window,
        model=facts.get("model"),
        delta_tokens=size - last_size if size is not None and last_size is not None else None,
        after_compaction=requests.follows_compaction(index),
        categories=conversation.carried_by(request),
        step_ms=request.step_ms,
    )

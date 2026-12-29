"""The model requests of a conversation as its Context view lists them."""

from __future__ import annotations

from bisect import bisect_left
from datetime import datetime  # noqa: TC003 — Pydantic resolves the model annotations.
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.attempt_totals import uncached_input

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.context.conversation import ContextRequest, Conversation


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


class RequestPoints:
    """Some consecutive attempts' requests, each made a point when it is asked for."""

    def __init__(self, conversation: Conversation, requests: Sequence[ContextRequest]) -> None:
        """``requests`` are all those of the attempts that they are of, in order."""
        self.conversation = conversation
        self.requests = requests
        places = conversation.places
        self._keys = [(places[each.attempt_id], each.place) for each in requests]
        #: The index of the first of them.
        self.first = conversation.first_request(self._keys[0][0]) if self._keys else 0

    def before(self, attempt: int, place: int) -> int:
        """The index of the first request after ``place`` in the log of the ``attempt``-th attempt.

        It is one more than the last request's if none follows.
        """
        return self.first + bisect_left(self._keys, (attempt, place))

    def prompt(self, index: int) -> int | None:
        """The reported size of a request, or None if it has none or is not here."""
        position = index - self.first
        if not 0 <= position < len(self.requests):
            return None
        size: int | None = self.requests[position].facts.get("prompt_tokens")
        return size

    def points(self, first: int, last: int) -> list[ContextPoint]:
        """The points of the requests from ``first`` to ``last`` that are here."""
        start = max(first, self.first)
        stop = min(last + 1, self.first + len(self.requests))
        return [self._point(index) for index in range(start, stop)]

    def _point(self, index: int) -> ContextPoint:
        request = self.requests[index - self.first]
        place, _ = self._keys[index - self.first]
        turn, attempt = self.conversation.attempts[place]
        facts = request.facts
        size, before = facts.get("prompt_tokens"), self.prompt(index - 1)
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
            delta_tokens=size - before if size is not None and before is not None else None,
            after_compaction=self._follows_compaction(index),
            categories=self.conversation.carried_by(request),
            step_ms=request.step_ms,
        )

    def _follows_compaction(self, index: int) -> bool:
        request, (place, _) = self.requests[index - self.first], self._keys[index - self.first]
        if index == self.first:
            # Only the conversation's own first is ever asked for without the one before it.
            before, seen = -1, 0
        else:
            before = self._keys[index - self.first - 1][0]
            seen = self.requests[index - self.first - 1].compactions
        if before == place:
            return request.compactions > seen
        between = self.conversation.attempts[max(before, 0) : place]
        return (
            sum(attempt.totals.compactions for _, attempt in between) + request.compactions > seen
        )

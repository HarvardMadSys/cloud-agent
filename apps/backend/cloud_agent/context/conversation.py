"""A conversation as its context is read: its turns, their model requests and what fed them.

A request carries what its own attempt recorded before it, since the last compaction if there was
one, and before that what the last attempt of each earlier turn left. The first part comes from the
store. This module adds the second.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from cloud_agent.domain.carried_context import CATEGORIES
from cloud_agent.domain.span_ids import span_id

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from cloud_agent.domain.carried_context import AttemptContext, Category

#: Tokens by category, in the order of ``CATEGORIES``.
type Vector = list[int]


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextAttempt:
    """One attempt of a turn. A later one replaces it, so only the last stays in the context."""

    id: int
    totals: AttemptContext


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextTurnRow:
    """One turn, with its attempts in order."""

    job_id: str
    turn_no: int
    created_at: datetime
    runtime: str | None
    model: str | None
    state: str
    #: A fork's copy of a turn: its texts are stored with the conversation it came from.
    copied: bool
    #: The owner's prompt: its characters, and their estimate.
    prompt_chars: int
    prompt_tokens: int
    attempts: Sequence[ContextAttempt] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextRequest:
    """One request of the conversation's own agent, as its answer told of it."""

    attempt_id: int
    #: The number of the answer, and its place in the attempt's log.
    no: int
    place: int
    at: datetime | None
    #: How many compactions there had been in the attempt.
    compactions: int
    #: What it carried of its own attempt.
    carried: Vector
    #: The tokens and the model of the answer.
    facts: Mapping[str, Any]
    #: From its answer's start to that of the attempt's next request, or to the last that was recorded.
    step_ms: int | None

    @property
    def span_id(self) -> str:
        """The address of the answer."""
        return span_id(self.attempt_id, self.no)


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextMark:
    """Something that entered, left or changed the context, or that said how large it is."""

    attempt_id: int
    no: int
    name: str
    #: Where in the log it was over.
    place: int
    at: datetime | None
    #: How long the text is that it added, and its estimate.
    chars: int | None
    tokens: int | None
    #: Whether it is a compaction that was completed.
    compacts: bool
    data: Mapping[str, Any]

    @property
    def span_id(self) -> str:
        """The address of its span."""
        return span_id(self.attempt_id, self.no)


class CarriedText(NamedTuple):
    """A text that a request can carry: what went into a span, or what came out of it."""

    attempt_id: int
    no: int
    side: Literal["input", "output"]
    #: Where in the attempt's log it was there.
    place: int
    #: How many compactions there had been in the attempt.
    compactions: int
    category: Category
    tokens: int
    chars: int
    #: It was cut when it was stored.
    cut: bool
    #: The tool, or the event.
    name: str | None

    @property
    def key(self) -> str:
        """Tells it from every other text."""
        return f"{span_id(self.attempt_id, self.no)}:{self.side}"


class Part(NamedTuple):
    """The texts of one attempt since its last compaction."""

    turn: ContextTurnRow
    attempt_id: int
    #: How many compactions there had been by then.
    compactions: int
    #: Only those before this place in its log.
    before: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Sources:
    """Where what a request carried comes from, in the order of the conversation."""

    parts: Sequence[Part]
    #: The turns whose prompts it carried.
    prompts: Sequence[ContextTurnRow]
    #: The turn of the last compaction before it. What is older was compacted.
    compacted_in: ContextTurnRow | None


class Conversation:
    """The turns of a conversation in order, and where in them each request is."""

    def __init__(self, thread_id: str, turns: Sequence[ContextTurnRow]) -> None:
        """Count the requests of ``turns`` and what each attempt starts with."""
        self.thread_id = thread_id
        self.turns = turns
        #: Every attempt in order, with its turn.
        self.attempts = [(turn, attempt) for turn in turns for attempt in turn.attempts]
        #: Where each attempt stands in :attr:`attempts`.
        self.places = {attempt.id: place for place, (_, attempt) in enumerate(self.attempts)}
        #: How many requests there are up to the end of each attempt.
        self._ends = list(accumulate(each.totals.requests for _, each in self.attempts))
        self._bases = _bases(turns)

    @property
    def requests(self) -> int:
        """How many requests there are."""
        return self._ends[-1] if self._ends else 0

    def first_request(self, place: int) -> int:
        """The index of the first request of the attempt at ``place``."""
        return self._ends[place - 1] if place else 0

    def attempts_of(self, first: int, last: int) -> range:
        """The places of the attempts that have the requests from ``first`` to ``last``."""
        return range(bisect_right(self._ends, first), bisect_right(self._ends, last) + 1)

    def carried_by(self, request: ContextRequest) -> Vector:
        """Everything that ``request`` carried."""
        if request.compactions:
            return request.carried
        return _sum(self._bases[request.attempt_id], request.carried)

    def sources_of(self, request: ContextRequest) -> Sources:
        """Where the texts that ``request`` carried are."""
        place = self.places[request.attempt_id]
        asking, _ = self.attempts[place]
        parts = [Part(asking, request.attempt_id, request.compactions, request.place)]
        if request.compactions:
            return Sources(parts=parts, prompts=(), compacted_in=asking)
        prompts = [asking]
        for turn in reversed(self.turns[: self.turns.index(asking)]):
            if turn.attempts:
                kept = turn.attempts[-1]
                parts.append(Part(turn, kept.id, kept.totals.compactions, None))
                if kept.totals.compactions:
                    break
            prompts.append(turn)
        compacted_in = parts[-1].turn if len(parts) > 1 and parts[-1].compactions else None
        return Sources(
            parts=parts[::-1],
            prompts=[turn for turn in reversed(prompts) if not turn.copied],
            compacted_in=compacted_in,
        )

    def is_superseded(self, place: int) -> bool:
        """Whether another attempt of the turn replaced the one at ``place``."""
        turn, attempt = self.attempts[place]
        return attempt is not turn.attempts[-1]


def vector(tokens: Mapping[str, int]) -> Vector:
    """``tokens`` by category as a vector."""
    return [tokens.get(category, 0) for category in CATEGORIES]


def _bases(turns: Sequence[ContextTurnRow]) -> dict[int, Vector]:
    """What each attempt starts with: what the turns before it left, and its own turn's prompt."""
    bases: dict[int, Vector] = {}
    left = vector({})
    for turn in turns:
        if not turn.copied:
            left = _sum(left, vector({"user": turn.prompt_tokens}))
        bases.update((attempt.id, left) for attempt in turn.attempts)
        if turn.attempts:
            kept = turn.attempts[-1].totals
            own = vector(kept.carried)
            left = own if kept.compactions else _sum(left, own)
    return bases


def _sum(left: Vector, right: Vector) -> Vector:
    return [a + b for a, b in zip(left, right, strict=True)]

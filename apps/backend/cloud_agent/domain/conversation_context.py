"""A conversation as its context is read: its turns, their model requests and what fed them.

A request carries what its own attempt recorded before it, since the last compaction if there was
one, and before that what the last attempt of each earlier turn left. The first part comes from the
store. This module adds the second.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import accumulate
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from cloud_agent.domain.carried_context import CATEGORIES, PLATFORM
from cloud_agent.domain.span_ids import span_id

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from cloud_agent.domain.carried_context import AttemptContext, Category

#: Tokens by category, in the order of ``CATEGORIES``.
type Vector = list[int]
#: What went into a span, or what came out of it.
type Side = Literal["input", "output"]


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnAttempt:
    """One attempt of a turn. A later one replaces it, so only the last stays in the context."""

    id: int
    totals: AttemptContext


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationTurn:
    """One turn, with its attempts in order."""

    job_id: str
    turn_no: int
    created_at: datetime
    runtime: str | None
    model: str | None
    state: str
    #: A fork's copy of a turn: its texts are stored with the conversation it came from.
    copied: bool
    #: The owner's prompt: its characters, and their estimate in tokens.
    prompt_chars: int
    prompt_tokens: int
    attempts: Sequence[TurnAttempt] = ()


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
    #: From the start of its answer to that of the attempt's next one, or to the last thing that
    #: the attempt recorded.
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
    #: Where in the attempt's log it was over.
    place: int
    at: datetime | None
    #: How long the text is that it added, and its estimate in tokens.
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
    """A text that a request can carry."""

    attempt_id: int
    no: int
    side: Side
    #: Where in the attempt's log it was there.
    place: int
    #: How many compactions there had been in the attempt.
    compactions: int
    category: Category
    tokens: int
    chars: int
    #: It was cut when it was stored.
    cut: bool
    #: The platform wrapped the prompt in it, and no record holds it.
    platform: bool
    #: The tool, or the event.
    name: str | None

    @property
    def span_id(self) -> str:
        """The address of its span."""
        return span_id(self.attempt_id, self.no)

    @property
    def key(self) -> str:
        """Tells it from every other text."""
        return f"{self.span_id}:{self.side}"


class Part(NamedTuple):
    """The texts of one attempt since its last compaction."""

    turn: ConversationTurn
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
    prompts: Sequence[ConversationTurn]
    #: The turn of the last compaction before it. What is older was compacted.
    compacted_in: ConversationTurn | None


class Conversation:
    """The turns of a conversation in order, and where in them each request is."""

    def __init__(self, thread_id: str, turns: Sequence[ConversationTurn]) -> None:
        """Count the requests of ``turns`` and what each attempt starts with."""
        self.thread_id = thread_id
        self.turns = turns
        #: Every attempt in order, with its turn.
        self.attempts = [(turn, attempt) for turn in turns for attempt in turn.attempts]
        #: Where each attempt stands in :attr:`attempts`, by its id.
        self.places = {attempt.id: place for place, (_, attempt) in enumerate(self.attempts)}
        #: How many requests there are up to the end of each attempt.
        self._ends = list(accumulate(attempt.totals.requests for _, attempt in self.attempts))
        #: How many compactions there had been when each attempt started.
        self._compactions = [
            0,
            *accumulate(attempt.totals.compactions for _, attempt in self.attempts),
        ]
        self._bases = _bases(turns)

    @property
    def requests(self) -> int:
        """How many requests there are."""
        return self._ends[-1] if self._ends else 0

    @property
    def compactions(self) -> int:
        """How many compactions there were."""
        return self._compactions[-1]

    def first_request(self, attempt_id: int) -> int:
        """The index of the attempt's first request among all of the conversation's."""
        place = self.places[attempt_id]
        return self._ends[place - 1] if place else 0

    def attempts_of(self, first: int, last: int) -> list[int]:
        """The attempts that have the requests from ``first`` to ``last``."""
        start, stop = bisect_right(self._ends, first), bisect_right(self._ends, last) + 1
        return [attempt.id for _, attempt in self.attempts[start:stop] if attempt.totals.requests]

    def carried_by(self, request: ContextRequest) -> Vector:
        """Everything that ``request`` carried."""
        if request.compactions:
            return request.carried
        return _sum(self._bases[request.attempt_id], request.carried)

    def compactions_until(self, request: ContextRequest) -> int:
        """How many compactions there had been in the conversation before ``request``."""
        return self._compactions[self.places[request.attempt_id]] + request.compactions

    def sources_of(self, request: ContextRequest) -> Sources:
        """Where the texts that ``request`` carried are."""
        asking, _ = self.attempts[self.places[request.attempt_id]]
        parts = [Part(asking, request.attempt_id, request.compactions, request.place)]
        if request.compactions:
            return Sources(parts=parts, prompts=(), compacted_in=asking)
        prompts = [asking]
        compacted_in = None
        for turn in reversed(self.turns[: self.turns.index(asking)]):
            if turn.attempts:
                kept = turn.attempts[-1]
                parts.append(Part(turn, kept.id, kept.totals.compactions, None))
                if kept.totals.compactions:
                    compacted_in = turn
                    break
            prompts.append(turn)
        return Sources(
            parts=parts[::-1],
            prompts=[turn for turn in reversed(prompts) if not turn.copied],
            compacted_in=compacted_in,
        )

    def is_superseded(self, attempt_id: int) -> bool:
        """Whether another attempt of the turn replaced this one."""
        turn, attempt = self.attempts[self.places[attempt_id]]
        return attempt is not turn.attempts[-1]


class Requests:
    """The requests of some attempts that follow each other, each by its index among all."""

    def __init__(self, conversation: Conversation, listed: Sequence[ContextRequest]) -> None:
        """``listed`` has every request of the attempts that it has any of, in order."""
        self.conversation = conversation
        self._listed = listed
        self._keys = [(conversation.places[each.attempt_id], each.place) for each in listed]
        first = conversation.first_request(listed[0].attempt_id) if listed else 0
        #: The indices of these requests.
        self.indices = range(first, first + len(listed))

    def __getitem__(self, index: int) -> ContextRequest:
        """The request at ``index``."""
        return self._listed[self.indices.index(index)]

    def get(self, index: int) -> ContextRequest | None:
        """The request at ``index``, or None if it is not one of these."""
        return self[index] if index in self.indices else None

    def next_after(self, attempt_id: int, place: int) -> int:
        """The index of the first request after ``place`` in the log of an attempt.

        It is one more than the last request's if none follows. In an attempt whose requests are
        older than these, it is that of its first, which :meth:`get` does not find.
        """
        first = self.conversation.first_request(attempt_id)
        if first < self.indices.start:
            return first
        key = (self.conversation.places[attempt_id], place)
        return self.indices.start + bisect_left(self._keys, key)

    def follows_compaction(self, index: int) -> bool:
        """Whether a compaction lies between this request and the one before it."""
        before, until = self.get(index - 1), self.conversation.compactions_until
        return until(self[index]) > (until(before) if before is not None else 0)


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextOverview:
    """A conversation's newest requests and what changed its context."""

    conversation: Conversation
    #: The newest, and before them the rest of the attempt that the first of them is of.
    requests: Requests
    #: Those around the largest, or None if no request said how large it is.
    largest: Requests | None
    marks: Sequence[ContextMark]
    #: What the newest attempt that was measured sent ahead of the conversation, each report as it
    #: came and without the names of its tools.
    prefixes: Sequence[Any]


@dataclass(frozen=True, slots=True, kw_only=True)
class CarriedTexts:
    """The texts that some requests carried."""

    requests: Requests
    #: By the index of each request.
    sources: Mapping[int, Sources]
    #: The texts of each attempt and count of compactions that the sources name, in order.
    texts: Mapping[tuple[int, int], Sequence[CarriedText]]
    #: There are more. The oldest are missing.
    capped: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class LeftOut:
    """How many recorded texts a request did not carry, by the reason."""

    compacted: int
    superseded_attempts: int
    subagent: int
    this_request_output: int


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestContext:
    """One request with all it carried."""

    index: int
    carried: CarriedTexts
    #: The beginnings of the largest texts, by their keys. A turn's prompt has the turn's id.
    previews: Mapping[str, str]
    left_out: LeftOut
    #: What its attempt was told of its context: reports by the CLI and the request meter, and
    #: compactions.
    marks: Sequence[ContextMark]


@dataclass(frozen=True, slots=True, kw_only=True)
class SpanText:
    """A part of what went into a span or came out of it."""

    kind: str
    name: str | None
    text: str
    #: How long all of it is.
    chars: int
    #: It was cut when it was stored.
    cut: bool


def vector(tokens: Mapping[str, int]) -> Vector:
    """``tokens`` by category as a vector."""
    return [tokens.get(category, 0) for category in CATEGORIES]


def recorded_texts(totals: AttemptContext) -> int:
    """How many texts an attempt recorded. Those of the platform are not among them."""
    return sum(
        share.items for key, share in totals.recorded.items() if not key.startswith(PLATFORM)
    )


def _bases(turns: Sequence[ConversationTurn]) -> dict[int, Vector]:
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

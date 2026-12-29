"""DNA bands: the texts each request carried, in order, keyed by identity.

Adapted from bowenliang123/dsh-context ``src/client/dna.ts`` (Apache-2.0, commit
32982aa6aa2c70fbda6b81281de98a72ea625001). The texts of a window of requests are read at once, each
attempt's with running totals, so a request's bands come from one run of each attempt it carries.
"""

from __future__ import annotations

from bisect import bisect_left
from itertools import accumulate
from operator import attrgetter
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.carried_context import Category  # noqa: TC001 — Pydantic resolves it.

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.context.context_points import RequestPoints
    from cloud_agent.context.conversation import CarriedText, Sources

MAX_DNA_REQUESTS = 60
#: Texts one request's bands list; past it, the earliest are folded into one.
MAX_DNA_ITEMS = 200

#: A text's key, category and tokens.
Item = tuple[str, Category, int]


class DnaRequest(BaseModel):
    """One request's texts, in the order of the conversation."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    span_id: str
    items: list[Item]
    #: Tokens of the earliest texts, folded together past ``MAX_DNA_ITEMS``.
    folded_tokens: int = Field(default=0, ge=0)


class DnaBands(BaseModel):
    """DNA bands for a window of requests, estimated."""

    model_config = ConfigDict(extra="forbid")

    requests: list[DnaRequest]
    #: The bounded read stopped early: the earliest texts are missing.
    texts_capped: bool = False


class _Part:
    """The texts of one attempt since a compaction, in order, with their running totals."""

    def __init__(self, texts: Sequence[CarriedText]) -> None:
        self.texts = texts
        self.items: list[Item] = [(text.key, text.category, text.tokens) for text in texts]
        self.totals = list(accumulate((text.tokens for text in texts), initial=0))

    def until(self, before: int | None) -> int:
        """How many of them come before a place in the log."""
        if before is None:
            return len(self.items)
        return bisect_left(self.texts, before, key=attrgetter("place"))


def window_bands(
    points: RequestPoints,
    sources: Mapping[int, Sources],
    texts: Mapping[tuple[int, int], Sequence[CarriedText]],
    *,
    capped: bool,
) -> DnaBands:
    """The bands of the requests whose ``sources`` were found, by their index.

    ``texts`` are those of each attempt and count of compactions that the sources name.
    """
    parts = {key: _Part(found) for key, found in texts.items()}
    return DnaBands(
        requests=[_bands(points, index, found, parts) for index, found in sources.items()],
        texts_capped=capped,
    )


def _bands(
    points: RequestPoints, index: int, sources: Sources, parts: Mapping[tuple[int, int], _Part]
) -> DnaRequest:
    """The last ``MAX_DNA_ITEMS`` of a request's texts, and what the earlier ones add up to."""
    prompts = {turn.job_id: turn for turn in sources.prompts}
    own = {part.turn.job_id: part for part in sources.parts}
    kept: list[Item] = []
    total = 0
    turns = {turn.job_id: turn for turn in (*sources.prompts, *(p.turn for p in sources.parts))}
    for turn in sorted(turns.values(), key=lambda turn: turn.turn_no, reverse=True):
        part = own.get(turn.job_id)
        held = parts.get((part.attempt_id, part.compactions)) if part is not None else None
        if part is not None and held is not None:
            end = held.until(part.before)
            total += held.totals[end]
            kept[:0] = held.items[max(0, end - MAX_DNA_ITEMS + len(kept)) : end]
        if turn.job_id in prompts:
            total += turn.prompt_tokens
            if len(kept) < MAX_DNA_ITEMS:
                kept.insert(0, (f"p{turn.job_id}", "user", turn.prompt_tokens))
    return DnaRequest(
        index=index,
        span_id=points.requests[index - points.first].span_id,
        items=kept,
        folded_tokens=total - sum(tokens for _, _, tokens in kept),
    )

"""What a conversation's texts are to a model request that carries them, and what an attempt holds.

Sizes are tokens estimated from stored texts (``cloud_agent_shared.text_tokens``), never a
provider's own count.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Final, Literal, NamedTuple, get_args

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

type Category = Literal[
    "user",
    "inject",
    "skill",
    "summary",
    "assistant",
    "reasoning",
    "tool_calls",
    "tool_results",
]
#: In the order that a chart stacks them.
CATEGORIES: Final[tuple[Category, ...]] = get_args(Category.__value__)
#: Starts a category in :attr:`AttemptContext.recorded` whose texts the platform wrapped the prompt
#: in, and that no record holds.
PLATFORM: Final = "platform_"


class Share(NamedTuple):
    """The texts of one category."""

    tokens: int
    items: int


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptContext:
    """What one attempt's own agent sent to its model and what texts it recorded."""

    #: Its answered requests. One that was cut before its size was told is not counted.
    requests: int
    #: Those of its subagents, whose contexts are their own.
    subagent_requests: int
    peak_prompt_tokens: int | None
    #: The size of the last request that has a known one, and when it was answered.
    latest_prompt_tokens: int | None
    latest_request_at: datetime | None
    #: How many tokens fit in the model, as last told.
    context_window: int | None
    compactions: int
    #: Every text by category, with those of the platform apart (:data:`PLATFORM`).
    recorded: Mapping[str, Share]
    #: The tokens by category that a next request would carry of this attempt.
    carried: Mapping[str, int]
    #: Whether one of the texts was cut when it was stored, so that it counts for too little.
    texts_cut: bool


CONTEXT_TOTALS: Final = tuple(field.name for field in fields(AttemptContext))

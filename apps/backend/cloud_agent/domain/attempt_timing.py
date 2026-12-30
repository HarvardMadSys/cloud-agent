"""When an attempt ran, and what it did then."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, get_args

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: What a model writes: its thinking, its texts and the arguments of its tool calls.
type WrittenKind = Literal["reasoning", "text", "toolarg"]
WRITTEN_KINDS: Final[tuple[WrittenKind, ...]] = get_args(WrittenKind.__value__)


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptTiming:
    """What an attempt's time went to. Times are in milliseconds since 1970."""

    started: int
    ended: int
    #: When at least one tool ran: apart from each other, and in order.
    tools: Sequence[tuple[int, int]]
    tool_calls: int
    #: Calls that nothing says the length of.
    untimed_tool_calls: int
    #: How long the attempt's own agent took to write each kind, and how many of it are timed.
    written: Mapping[WrittenKind, tuple[int, int]]

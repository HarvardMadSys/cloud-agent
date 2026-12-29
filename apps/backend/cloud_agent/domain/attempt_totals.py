"""What an attempt adds up to, and what the attempts of a turn or a conversation do together.

A count that no runtime told is None and never zero.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, Field, NonNegativeInt

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable
    from datetime import datetime

    from cloud_agent.domain.trajectory import Attempt


class TokenCounts(BaseModel):
    """The tokens that agents reported of their own model calls, each call counted once."""

    #: All the input, cached or not. None if a call that was counted did not say it.
    prompt_tokens: NonNegativeInt | None = None
    #: What the runtime calls input: Codex's has the cached part, and Claude Code's does not.
    input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    cache_read_tokens: NonNegativeInt | None = None
    cache_write_tokens: NonNegativeInt | None = None
    #: A part of the output.
    reasoning_tokens: NonNegativeInt | None = None


TOKEN_COUNTS: Final = tuple(TokenCounts.model_fields)


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptTotals:
    """The sums over one attempt's spans."""

    tool_calls: int
    failed_tool_calls: int
    #: Those of which it is not known how long they ran.
    untimed_tool_calls: int
    #: The time during which at least one tool call ran, so parallel ones count once.
    tools_ms: int
    #: Whether the sandbox measured every one of the calls.
    tools_exact: bool
    #: From the first thing that was recorded to the last.
    recorded_ms: int
    #: When the agent had written its first text or reasoning, or called its first tool.
    first_output_at: datetime | None
    prompt_tokens: int | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    reasoning_tokens: int | None

    @property
    def model_ms(self) -> int:
        """The time outside its tools, which is the model's and the agent's own."""
        return max(0, self.recorded_ms - self.tools_ms)

    @property
    def counted(self) -> bool:
        """Whether the runtime told any count of tokens."""
        return any(getattr(self, name) is not None for name in TOKEN_COUNTS)


TOTALS: Final = tuple(field.name for field in fields(AttemptTotals))


def sum_tokens(attempts: Iterable[AttemptTotals]) -> TokenCounts:
    """The tokens of ``attempts`` together."""
    counted = [totals for totals in attempts if totals.counted]
    sums = {name: _known_sum(getattr(totals, name) for totals in counted) for name in TOKEN_COUNTS}
    if any(totals.prompt_tokens is None for totals in counted):
        sums["prompt_tokens"] = None
    return TokenCounts(**sums)


def output_rate(attempts: Collection[AttemptTotals]) -> float | None:
    """Output tokens a second outside of tools, over the attempts of which both are known."""
    rated = [
        (totals.output_tokens, totals.model_ms)
        for totals in attempts
        if totals.output_tokens is not None and totals.model_ms
    ]
    model_ms = sum(ms for _, ms in rated)
    return 1000 * sum(tokens for tokens, _ in rated) / model_ms if model_ms else None


class ConversationTokens(TokenCounts):
    """A conversation's tokens, how much of its input was cached, and how fast it wrote."""

    turns: NonNegativeInt
    #: None if a turn does not say what part of its input was cached.
    uncached_input_tokens: NonNegativeInt | None = None
    #: Cache reads over all input.
    cache_hit_ratio: float | None = Field(None, ge=0, le=1)
    output_tokens_per_second: float | None = Field(None, ge=0)


class TurnTimes(BaseModel):
    """Where a turn's time went, over all its attempts."""

    #: None if one of its tool calls has no known length, as for the next.
    model_seconds: float | None = Field(None, ge=0)
    tool_seconds: float | None = Field(None, ge=0)
    #: From the start of its first attempt to its first complete output. It includes the start of
    #: the sandbox and the agent, and is not the time to the first token.
    first_output_seconds: float | None = Field(None, ge=0)
    output_tokens_per_second: float | None = Field(None, ge=0)


def conversation_tokens(turns: Collection[Collection[Attempt]]) -> ConversationTokens:
    """The tokens of a conversation, given the attempts of each of its turns."""
    totals = _totals(attempt for attempts in turns for attempt in attempts)
    tokens = sum_tokens(totals)
    prompt, read = tokens.prompt_tokens, tokens.cache_read_tokens
    uncached = None
    if prompt is not None and read is not None:
        uncached = prompt - read - (tokens.cache_write_tokens or 0)
    split = uncached is not None and uncached >= 0
    return ConversationTokens(
        **tokens.model_dump(),
        turns=len(turns),
        uncached_input_tokens=uncached if split else None,
        cache_hit_ratio=read / prompt if split and read is not None and prompt else None,
        output_tokens_per_second=output_rate(totals),
    )


def turn_times(attempts: Collection[Attempt]) -> TurnTimes:
    """Where the time of a turn went, given its attempts, oldest first."""
    totals = _totals(attempts)
    timed = bool(totals) and not any(each.untimed_tool_calls for each in totals)
    first = next((each.first_output_at for each in totals if each.first_output_at), None)
    waited = (first - next(iter(attempts)).started_at).total_seconds() if first else None
    return TurnTimes(
        model_seconds=sum(each.model_ms for each in totals) / 1000 if timed else None,
        tool_seconds=sum(each.tools_ms for each in totals) / 1000 if timed else None,
        # The clocks of two machines can disagree.
        first_output_seconds=waited if waited is not None and waited >= 0 else None,
        output_tokens_per_second=output_rate(totals),
    )


def _totals(attempts: Iterable[Attempt]) -> list[AttemptTotals]:
    return [attempt.totals for attempt in attempts if attempt.totals is not None]


def _known_sum(counts: Iterable[int | None]) -> int | None:
    known = [count for count in counts if count is not None]
    return sum(known) if known else None

"""What an attempt adds up to, and what the attempts of a turn or a conversation do together.

A count that no runtime told is None and never zero.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any, Final

from pydantic import BaseModel, Field, NonNegativeInt

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence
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

#: The names of the events that say what the platform did around the agent, and so nothing of when the
#: agent worked. Not ``turn_started`` and ``cancelled_by_owner``: the agent runs from the one and
#: until the other.
PLATFORM_EVENTS: Final = frozenset(
    {
        # The host's, before the prompt.
        "started",
        "base_imported",
        "checked_out",
        "environment_prepared",
        "initial_archive",
        "subscription_models",
        "subscription_sign_in_waiting",
        "subscription_signed_in",
        "uploads_imported",
        # The host's, once the agent is done.
        "shared_tool_errors_observed",
        "shared_workspace_settled",
        # The control plane's (:mod:`cloud_agent.domain.notices`).
        "attempt_aborted",
        "attempt_superseded",
        "records_lost",
        "sandbox_incident",
        "workspace_preparing",
        "workspace_ready",
        # Of earlier releases.
        "checkpoint_export_failed",
        "checkpoint_exported",
        "cold_fallback",
        "context_restored",
        "hot_fallback",
        "publish_rejected",
        "published",
        "publishing",
        "residency_unusable",
        "session_archived_pr_merged",
        "setup",
        "shared_snapshot_publish_rejected",
        "shared_snapshot_publish_retry_exhausted",
        "shared_snapshot_published",
        "shared_snapshot_publishing",
        "warm_fallback",
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptTotals:
    """The sums over one attempt's spans."""

    tool_calls: int
    failed_tool_calls: int
    #: Those of which it is not known how long they ran. Not those that the runtime told of only
    #: once they were over, which count for no time.
    untimed_tool_calls: int
    #: The time during which at least one tool call ran, so parallel ones count once.
    tools_ms: int
    #: Whether the sandbox measured every one of the calls that this time is made of.
    tools_exact: bool
    #: From the prompt's handover to the last that was recorded of the agent, so without the
    #: sandbox's start and the platform's wrap-up (:data:`PLATFORM_EVENTS`).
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


def sum_tokens(attempts: Iterable[Attempt]) -> TokenCounts:
    """The tokens of ``attempts`` together."""
    counted = [totals for totals in _totals(attempts) if totals.counted]
    sums = {name: _known_sum(getattr(totals, name) for totals in counted) for name in TOKEN_COUNTS}
    # Not all the input, if an attempt did not say its part. One that was cut says that it had none.
    if any(totals.prompt_tokens is None and totals.input_tokens != 0 for totals in counted):
        sums["prompt_tokens"] = None
    return TokenCounts(**sums)


def output_rate(attempts: Iterable[Attempt]) -> float | None:
    """Output tokens a second outside of tools, over the attempts of which both are known."""
    rated = [
        (totals.output_tokens, totals.model_ms)
        for totals in _totals(attempts)
        if totals.output_tokens is not None and totals.model_ms and not totals.untimed_tool_calls
    ]
    model_ms = sum(ms for _, ms in rated)
    return 1000 * sum(tokens for tokens, _ in rated) / model_ms if model_ms else None


class ThreadStats(TokenCounts):
    """A conversation's tokens, how much of its input was cached, and how fast it was written."""

    turns: NonNegativeInt
    #: None if an attempt does not say how much of its input was cached.
    uncached_input_tokens: NonNegativeInt | None = None
    #: Cache reads over all input.
    cache_hit_ratio: float | None = Field(default=None, ge=0, le=1)
    output_tokens_per_second: float | None = Field(default=None, ge=0)


class SessionStatistics(BaseModel):
    """Where the time of a turn's attempts went, as far as it was recorded."""

    #: None if a tool call has no known length, as for the next.
    model_seconds: float | None = Field(default=None, ge=0)
    tool_seconds: float | None = Field(default=None, ge=0)
    #: From the start of the first attempt to the first complete output. It includes the start of
    #: the sandbox and the agent, and is not the time to the first token.
    first_output_seconds: float | None = Field(default=None, ge=0)
    output_tokens_per_second: float | None = Field(default=None, ge=0)


def thread_stats(turns: Collection[Iterable[Attempt]]) -> ThreadStats:
    """The statistics of a conversation, given the attempts of each of its turns."""
    attempts = [attempt for attempts in turns for attempt in attempts]
    tokens = sum_tokens(attempts)
    prompt, read = tokens.prompt_tokens, tokens.cache_read_tokens
    silent = any(
        each.prompt_tokens and each.cache_read_tokens is None for each in _totals(attempts)
    )
    uncached = None if silent else uncached_input(tokens.model_dump())
    hit = None if uncached is None or read is None or not prompt else read / prompt
    return ThreadStats(
        **tokens.model_dump(),
        turns=len(turns),
        uncached_input_tokens=uncached,
        cache_hit_ratio=hit,
        output_tokens_per_second=output_rate(attempts),
    )


def uncached_input(counts: Mapping[str, Any]) -> int | None:
    """How much of the input in ``counts`` was neither read from a cache nor written to one."""
    prompt, read = counts.get("prompt_tokens"), counts.get("cache_read_tokens")
    if prompt is None or read is None:
        return None
    rest: int = prompt - read - (counts.get("cache_write_tokens") or 0)
    return rest if rest >= 0 else None


def session_statistics(attempts: Sequence[Attempt]) -> SessionStatistics:
    """The statistics of a turn, given its attempts, oldest first."""
    # An attempt that ended before the agent said anything took no time of the model.
    spoke = [(each, each.first_output_at) for each in _totals(attempts) if each.first_output_at]
    if not spoke:
        return SessionStatistics()
    timed = not any(each.untimed_tool_calls for each, _ in spoke)
    waited = (spoke[0][1] - attempts[0].started_at).total_seconds()
    return SessionStatistics(
        model_seconds=sum(each.model_ms for each, _ in spoke) / 1000 if timed else None,
        tool_seconds=sum(each.tools_ms for each, _ in spoke) / 1000 if timed else None,
        # The clocks of two machines can disagree.
        first_output_seconds=waited if waited >= 0 else None,
        output_tokens_per_second=output_rate(attempts),
    )


def _totals(attempts: Iterable[Attempt]) -> list[AttemptTotals]:
    return [attempt.totals for attempt in attempts if attempt.totals is not None]


def _known_sum(counts: Iterable[int | None]) -> int | None:
    known = [count for count in counts if count is not None]
    return sum(known) if known else None

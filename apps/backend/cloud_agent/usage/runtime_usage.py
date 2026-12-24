"""One turn's token usage as its agent reported it, ready to be summed.

- **input** (``tokens_in``) counts every input token, cached or not, only where the
  agent's counters establish that sum: Claude Code and pi report uncached input, cache
  reads and cache writes as disjoint counters, Codex's ``inputTokens`` already includes
  cached input, and any other agent's input stays unknown.
- **reasoning** is reported by Codex alone, as a part of output, never added to it.

The provider keeps the bill: no cost and no request count is ever known here. An
attempt that reported nothing is coverage, never zero usage.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from cloud_agent.domain.thread_stats import rollup_normalized_input_tokens
from cloud_agent.usage.sums import USAGE_METRICS, UsageSums, UsageUnknownRows

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.thread_stats import AttemptStatsRollup


RuntimeUsageStatus = Literal["pending", "available", "partial", "unavailable"]


class RuntimeJobUsage(BaseModel):
    """One turn's runtime-reported usage across every attempt it made."""

    status: RuntimeUsageStatus
    totals: UsageSums | None = None
    unknown_rows: UsageUnknownRows | None = None


def _attempt_metrics(runtime: str | None, rollup: AttemptStatsRollup) -> dict[str, int | None]:
    return {
        "tokens_in": rollup_normalized_input_tokens(runtime=runtime, rollups=[rollup]),
        "tokens_out": rollup.output_tokens,
        "cache_read": rollup.cache_read_tokens,
        "cache_write": rollup.cache_write_tokens,
        "reasoning": rollup.reasoning_tokens,
    }


def summarize_runtime_job(job: Mapping[str, Any], *, terminal: bool) -> RuntimeJobUsage:
    """Reduce one turn's attempt rollups (``job["usage"]``) to its reported usage.

    A turn still running waits for its report; a finished one without any is unavailable.
    """
    runtime = job.get("runtime")
    attempts = job.get("usage") or []
    rollups = [row["rollup"] for row in attempts if row["rollup"] is not None]
    reported = [_attempt_metrics(runtime, rollup) for rollup in rollups if rollup.saw_usage]
    if not reported:
        return RuntimeJobUsage(status="unavailable" if terminal else "pending")
    sums: dict[str, int | None] = {}
    unknown: dict[str, int] = {}
    for name in USAGE_METRICS:
        known = [value for metrics in reported if (value := metrics[name]) is not None]
        sums[name] = sum(known) if known else None
        unknown[name] = len(reported) - len(known)
    return RuntimeJobUsage(
        status="partial" if terminal and len(reported) < len(attempts) else "available",
        totals=UsageSums.model_validate(sums),
        unknown_rows=UsageUnknownRows.model_validate(unknown),
    )

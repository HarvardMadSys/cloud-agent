"""A conversation's Timing Stats: where the executions' time went.

Adapted from bowenliang123/dsh-context's ``statsTiming.tsx`` and ``timingStrip.tsx`` (Apache-2.0,
commit 32982aa6aa2c70fbda6b81281de98a72ea625001). Each attempt contributes its own time, so the wait
before a retry belongs to no one. Inside it an instant is a tool run or model and harness time,
which nothing separates; how long the agent's own thinking, texts and tool arguments took to be
written divides that. Overlaps count once.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

TimingKind = Literal["reasoning", "text", "toolarg", "tools", "unsplit"]
TIMING_KINDS: tuple[TimingKind, ...] = ("reasoning", "text", "toolarg", "tools", "unsplit")
#: What the model writes, whose durations are carved out of the unsplit time.
WrittenKind = Literal["reasoning", "text", "toolarg"]
WRITTEN_KINDS: tuple[WrittenKind, ...] = ("reasoning", "text", "toolarg")
MAX_STRIP_SEGMENTS = 1_200


class TimingSegment(BaseModel):
    """One stretch of an execution with a single label."""

    model_config = ConfigDict(extra="forbid")

    kind: TimingKind
    start_ms: int
    end_ms: int


class ThreadTiming(BaseModel):
    """Where the executions' time went."""

    model_config = ConfigDict(extra="forbid")

    active_ms: int = Field(ge=0)
    totals: dict[TimingKind, int]
    executions: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    #: Calls that nothing says the length of (crashed, cancelled, still running).
    untimed_tool_calls: int = Field(ge=0)
    #: How many of each the model wrote in a known time.
    blocks: dict[WrittenKind, int]
    segments: list[TimingSegment]
    segments_merged: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class AttemptTiming:
    """When an attempt ran, in milliseconds since 1970, and what it did then."""

    started: int
    ended: int
    #: When at least one tool ran: apart from each other, and in order.
    tools: Sequence[tuple[int, int]]
    tool_calls: int
    untimed_tool_calls: int
    #: The milliseconds and the number of what the main agent wrote.
    written: Mapping[WrittenKind, tuple[int, int]]


def _label(
    attempt: AttemptTiming, totals: dict[TimingKind, int]
) -> list[tuple[TimingKind, int, int]]:
    """An attempt's labelled stretches; its totals added to ``totals``."""
    segments: list[tuple[TimingKind, int, int]] = []
    cursor = attempt.started
    for start, end in attempt.tools:
        start, end = max(start, cursor), min(end, attempt.ended)
        if end > start:
            segments += [("unsplit", cursor, start), ("tools", start, end)]
            cursor = end
    segments.append(("unsplit", cursor, attempt.ended))
    segments = [(kind, start, end) for kind, start, end in segments if end > start]
    for kind, start, end in segments:
        totals[kind] += end - start
    # What was written divides the model and harness time, never more than there is.
    pool = sum(end - start for kind, start, end in segments if kind == "unsplit")
    for written in WRITTEN_KINDS:
        take = min(attempt.written[written][0], pool)
        totals[written] += take
        totals["unsplit"] -= take
        pool -= take
    return segments


def assemble_timing(attempts: Sequence[AttemptTiming]) -> ThreadTiming:
    """Fold the attempts' recorded timing."""
    totals: dict[TimingKind, int] = dict.fromkeys(TIMING_KINDS, 0)
    segments: list[tuple[TimingKind, int, int]] = []
    ordered = sorted(attempts, key=lambda attempt: attempt.started)
    for attempt in ordered:
        segments += _label(attempt, totals)
    bounded, merged = _bounded_segments(segments)
    return ThreadTiming(
        active_ms=sum(attempt.ended - attempt.started for attempt in ordered),
        totals=totals,
        executions=len(ordered),
        tool_calls=sum(attempt.tool_calls for attempt in ordered),
        untimed_tool_calls=sum(attempt.untimed_tool_calls for attempt in ordered),
        blocks={kind: sum(each.written[kind][1] for each in ordered) for kind in WRITTEN_KINDS},
        segments=[
            TimingSegment(kind=kind, start_ms=start, end_ms=end) for kind, start, end in bounded
        ],
        segments_merged=merged,
    )


def _bounded_segments(
    segments: list[tuple[TimingKind, int, int]],
) -> tuple[list[tuple[TimingKind, int, int]], bool]:
    """Adjacent same-kind segments merged; past the bound, only the longest kept."""
    merged: list[tuple[TimingKind, int, int]] = []
    for kind, start, end in segments:
        if merged and merged[-1][0] == kind and merged[-1][2] == start:
            merged[-1] = (kind, merged[-1][1], end)
        else:
            merged.append((kind, start, end))
    if len(merged) <= MAX_STRIP_SEGMENTS:
        return merged, False
    keep = sorted(range(len(merged)), key=lambda i: merged[i][2] - merged[i][1], reverse=True)
    chosen = sorted(keep[:MAX_STRIP_SEGMENTS])
    return [merged[i] for i in chosen], True

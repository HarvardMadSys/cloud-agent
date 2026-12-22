"""What a stored attempt rollup keeps so that its reduction can resume.

An attempt's events are append-only and read in sequence order, so a reduction stored with the
sequence it reached resumes at the next event and ends where a full one would. Two parts grow with
the turn, and a stored state keeps only the newest of each whole:

- **Tool windows.** The oldest merged intervals are folded into a running sum. A window that reaches
back into them cannot be placed exactly.

- **Model calls.** The largest count each of a call's records reported counts. Older calls are
folded into totals and remembered by a 32-bit fingerprint of their id; a record that matches one
cannot be counted exactly.

Both cases raise :class:`RollupRebuildRequired`, and the caller reduces the attempt again from its
first event.
"""

from __future__ import annotations

import base64
import struct
import zlib
from bisect import bisect_left, bisect_right
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The key each token counter is stored under once normalized.
INPUT_KEY = "input_tokens"
OUTPUT_KEY = "output_tokens"
CACHE_READ_KEY = "cache_read_input_tokens"
CACHE_WRITE_KEY = "cache_creation_input_tokens"
REASONING_KEY = "reasoning_output_tokens"
_CANONICAL_ORDER = (INPUT_KEY, OUTPUT_KEY, CACHE_READ_KEY, CACHE_WRITE_KEY, REASONING_KEY)

#: Model calls a stored state keeps by response id; parallel subagents interleave only a few.
RECENT_RESPONSES = 32
#: Merged tool intervals a stored state keeps whole.
RECENT_TOOL_INTERVALS = 16
#: The most it keeps whole so that a call still open can close into them.
MAX_TOOL_INTERVALS = 256
#: More open tool calls than this and a reduction is not stored for resuming.
MAX_OPEN_TOOLS = 1_024


#: The causes :class:`RollupRebuildRequired` names.
TOOL_WINDOW_FOLDED = "tool_window_folded"
RESPONSE_FOLDED = "response_folded"


class RollupRebuildRequired(Exception):
    """A resumed reduction met an event its stored state cannot reduce exactly."""

    def __init__(self, cause: str) -> None:
        super().__init__(cause)
        self.cause = cause


def encode_time(value: datetime | None) -> str | None:
    """A timestamp as a state stores it."""
    return value.isoformat() if value is not None else None


def decode_time(value: str | None) -> datetime | None:
    """The timestamp :func:`encode_time` stored."""
    return None if value is None else datetime.fromisoformat(value)


def _interval_start(interval: tuple[datetime, datetime]) -> datetime:
    return interval[0]


def _interval_end(interval: tuple[datetime, datetime]) -> datetime:
    return interval[1]


class ToolTime:
    """The union of an attempt's completed tool windows: sorted, disjoint ``intervals``.

    What a stored state folded is in ``folded_seconds``, and ends at ``folded_end``.
    """

    def __init__(
        self,
        *,
        folded_seconds: float = 0.0,
        folded_end: datetime | None = None,
        intervals: list[tuple[datetime, datetime]] | None = None,
    ) -> None:
        self.folded_seconds = folded_seconds
        self.folded_end = folded_end
        self.intervals: list[tuple[datetime, datetime]] = intervals or []

    def add(self, start: datetime, end: datetime) -> None:
        """Join one window, ``start <= end``, to the union."""
        if self.folded_end is not None and start <= self.folded_end:
            raise RollupRebuildRequired(TOOL_WINDOW_FOLDED)
        intervals = self.intervals
        if not intervals or start > intervals[-1][1]:
            intervals.append((start, end))
            return
        # The intervals the window overlaps or touches.
        first = bisect_left(intervals, start, key=_interval_end)
        after = bisect_right(intervals, end, key=_interval_start)
        if first < after:
            start = min(start, intervals[first][0])
            end = max(end, intervals[after - 1][1])
        intervals[first:after] = [(start, end)]

    def seconds(self) -> float:
        """The union's length, added interval by interval in start order."""
        total = self.folded_seconds
        for start, end in self.intervals:
            total += (end - start).total_seconds()
        return total

    def stored(self, *, open_since: datetime | None) -> dict[str, Any]:
        """This union as a state stores it, all but its newest intervals folded.

        Intervals ending at or after ``open_since``, the start of the oldest open call, stay whole
        while they can: that call's window will reach them when it closes.
        """
        intervals = self.intervals
        keep = max(0, len(intervals) - RECENT_TOOL_INTERVALS)
        if open_since is not None:
            keep = min(keep, bisect_left(intervals, open_since, key=_interval_end))
        keep = max(keep, len(intervals) - MAX_TOOL_INTERVALS)
        folded_seconds = self.folded_seconds
        for start, end in intervals[:keep]:
            folded_seconds += (end - start).total_seconds()
        return {
            "folded_seconds": folded_seconds,
            "folded_end": encode_time(intervals[keep - 1][1] if keep else self.folded_end),
            "intervals": [
                [encode_time(start), encode_time(end)] for start, end in intervals[keep:]
            ],
        }

    @classmethod
    def from_stored(cls, data: Mapping[str, Any]) -> ToolTime:
        """The union :meth:`stored` kept."""
        return cls(
            folded_seconds=data["folded_seconds"],
            folded_end=decode_time(data["folded_end"]),
            intervals=[
                (datetime.fromisoformat(start), datetime.fromisoformat(end))
                for start, end in data["intervals"]
            ],
        )


class UsageTally:
    """Distinct usage records added up.

    ``disjoint`` adds input, cache reads and cache writes while every record carries all three (how
    Claude and pi report input); ``inclusive`` adds input while every record carries it (how Codex
    does). Each is ``None`` from the first record that lacks one of them.
    """

    def __init__(
        self,
        *,
        sums: dict[str, int] | None = None,
        disjoint: int | None = 0,
        inclusive: int | None = 0,
    ) -> None:
        self.sums: dict[str, int] = sums or {}
        self.disjoint = disjoint
        self.inclusive = inclusive

    def add(self, usage: Mapping[str, int]) -> None:
        """Count one record's normalized counters."""
        for key, value in usage.items():
            self.sums[key] = self.sums.get(key, 0) + value
        given, read, written = (
            usage.get(key) for key in (INPUT_KEY, CACHE_READ_KEY, CACHE_WRITE_KEY)
        )
        if self.disjoint is not None:
            if given is None or read is None or written is None:
                self.disjoint = None
            else:
                self.disjoint += given + read + written
        if self.inclusive is not None:
            self.inclusive = None if given is None else self.inclusive + given

    def add_all(self, usages: Sequence[Mapping[str, int]]) -> None:
        """Count many records at once, as calling :meth:`add` on each would."""
        for key in _CANONICAL_ORDER:
            values = [usage[key] for usage in usages if key in usage]
            if values:
                self.sums[key] = self.sums.get(key, 0) + sum(values)
        if self.disjoint is not None:
            self.disjoint = (
                self.disjoint
                + sum(
                    usage[INPUT_KEY] + usage[CACHE_READ_KEY] + usage[CACHE_WRITE_KEY]
                    for usage in usages
                )
                if all(
                    INPUT_KEY in usage and CACHE_READ_KEY in usage and CACHE_WRITE_KEY in usage
                    for usage in usages
                )
                else None
            )
        if self.inclusive is not None:
            self.inclusive = (
                self.inclusive + sum(usage[INPUT_KEY] for usage in usages)
                if all(INPUT_KEY in usage for usage in usages)
                else None
            )

    def merge(self, other: UsageTally) -> None:
        """Count every record another tally counted."""
        for key, value in other.sums.items():
            self.sums[key] = self.sums.get(key, 0) + value
        self.disjoint = (
            None
            if self.disjoint is None or other.disjoint is None
            else self.disjoint + other.disjoint
        )
        self.inclusive = (
            None
            if self.inclusive is None or other.inclusive is None
            else self.inclusive + other.inclusive
        )

    def copy(self) -> UsageTally:
        """An independent tally of the same records."""
        return UsageTally(sums=dict(self.sums), disjoint=self.disjoint, inclusive=self.inclusive)

    def stored(self) -> dict[str, Any]:
        """This tally as a state stores it."""
        return {"sums": self.sums, "disjoint": self.disjoint, "inclusive": self.inclusive}

    @classmethod
    def from_stored(cls, data: Mapping[str, Any]) -> UsageTally:
        """The tally :meth:`stored` kept."""
        return cls(sums=dict(data["sums"]), disjoint=data["disjoint"], inclusive=data["inclusive"])


class ResponseUsage:
    """Each model call's usage by response id: the largest count each counter reached.

    ``recent`` is in the order the calls last reported. Calls a stored state folded are in
    ``folded`` and, by the fingerprint of their id, in the sorted ``fingerprints``.
    """

    def __init__(
        self,
        *,
        recent: dict[str, dict[str, int]] | None = None,
        folded: UsageTally | None = None,
        fingerprints: list[int] | None = None,
    ) -> None:
        self.recent: dict[str, dict[str, int]] = recent or {}
        self.folded = folded or UsageTally()
        self.fingerprints: list[int] = fingerprints or []

    def add(self, response_id: str, usage: Mapping[str, int]) -> None:
        """Raise one call's counts to what this record of it reported."""
        current = self.recent.pop(response_id, None)
        if current is None:
            current = {}
            if self.fingerprints and _holds(self.fingerprints, fingerprint(response_id)):
                raise RollupRebuildRequired(RESPONSE_FOLDED)
        for key, value in usage.items():
            current[key] = max(current.get(key, 0), value)
        self.recent[response_id] = current

    def tally(self) -> UsageTally:
        """Every call's usage, counted once."""
        tally = self.folded.copy()
        tally.add_all(list(self.recent.values()))
        return tally

    def stored(self) -> dict[str, Any]:
        """These calls as a state stores them, all but the most recent folded."""
        names = list(self.recent)
        keep = max(0, len(names) - RECENT_RESPONSES)
        folded = self.folded.copy()
        folded.add_all([self.recent[name] for name in names[:keep]])
        fingerprints = sorted([*self.fingerprints, *map(fingerprint, names[:keep])])
        return {
            "recent": [[name, self.recent[name]] for name in names[keep:]],
            "folded": folded.stored(),
            "fingerprints": base64.b64encode(
                struct.pack(f">{len(fingerprints)}I", *fingerprints)
            ).decode("ascii"),
        }

    @classmethod
    def from_stored(cls, data: Mapping[str, Any]) -> ResponseUsage:
        """The calls :meth:`stored` kept."""
        raw = base64.b64decode(data["fingerprints"])
        return cls(
            recent={name: dict(usage) for name, usage in data["recent"]},
            folded=UsageTally.from_stored(data["folded"]),
            fingerprints=list(struct.unpack(f">{len(raw) // 4}I", raw)),
        )


def fingerprint(response_id: str) -> int:
    """A folded model call's 32-bit fingerprint, the same in every process.

    Two ids that share one only make a resumed read start over, never miscount.
    """
    return zlib.crc32(response_id.encode("utf-8", "surrogatepass"))


def _holds(fingerprints: list[int], value: int) -> bool:
    index = bisect_left(fingerprints, value)
    return index < len(fingerprints) and fingerprints[index] == value

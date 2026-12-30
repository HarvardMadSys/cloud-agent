"""Merging a native stream's adjacent per-token deltas into fewer stored rows."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from cloud_agent_host.cli_events.reply_preview import ReplyPreview

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from cloud_agent_host.bounded_output import HeldOutput
    from cloud_agent_host.cli_events.harness_event import HarnessEvent


#: Under this key a delta's row names its stream for the runner, which masks the stream's
#: pieces together and rebuilds the row around what may be stored. No stored event carries it.
STREAM = "stream"
#: Likewise, on the first event of the line that ends an item: the item whose streams are over.
ENDED_STREAM = "ended_stream"


@dataclass(frozen=True)
class StreamDelta:
    """One native record that only adds a few characters to a stream.

    ``path`` leads to the added text inside ``value``; ``render`` turns a
    record and its line into the row the platform stores for it. ``item`` is
    what the stream belongs to, ``channel`` which of its streams this is, and
    ``part`` the text within it, for a stream sent as several texts.
    """

    value: dict[str, Any]
    path: tuple[str, ...]
    delta: str
    line: str
    render: Callable[[dict[str, Any], str], HarnessEvent]
    item: str
    channel: str
    part: int | None = None

    def row(self, value: dict[str, Any], line: str) -> HarnessEvent:
        """The row for ``value``, a record of this stream, marked with the stream."""
        event = self.render(value, line)
        mark = {
            "item": self.item,
            "channel": self.channel,
            "part": self.part,
            "path": list(self.path),
        }
        return replace(event, payload={**event.payload, STREAM: mark})


def with_delta(value: dict[str, Any], path: Sequence[str], delta: str) -> dict[str, Any]:
    """``value`` with the text ``path`` leads to replaced by ``delta``."""
    head, *rest = path
    inner = value.get(head)
    if rest and isinstance(inner, dict):
        return {**value, head: with_delta(inner, rest, delta)}
    return {**value, head: delta}


def _escaped_chars(text: str) -> int:
    return len(json.dumps(text)) - 2


def _pieces(item: StreamDelta, max_chars: int) -> Iterator[StreamDelta]:
    """``item``, cut into several where its line is longer than a raw row keeps."""
    room = max_chars - len(json.dumps(with_delta(item.value, item.path, ""), separators=(",", ":")))
    if len(item.line) <= max_chars or room < max_chars // 2:
        yield item
        return
    start = 0
    while start < len(item.delta):
        size = room
        while _escaped_chars(piece := item.delta[start : start + size]) > room:
            size //= 2
        start += len(piece)
        value = with_delta(item.value, item.path, piece)
        line = json.dumps(value, separators=(",", ":"))
        yield replace(item, value=value, delta=piece, line=line)


class DeltaBatcher:
    """Merge adjacent per-token deltas of one native stream into fewer rows.

    Every row is a stored event and a control-plane request. Only *adjacent* deltas of the
    *same* stream are merged, so no text is dropped or reordered: the first piece goes out
    at once, later ones at most once per :attr:`INTERVAL_S`, and any other line flushes. A
    delta longer than a raw row keeps is cut into several, so each row holds its text whole.
    """

    INTERVAL_S = ReplyPreview.INTERVAL_S
    #: What a raw row keeps of its line, so merging never clips text.
    MAX_LINE_CHARS = 4000

    def __init__(self, held: HeldOutput, clock: Callable[[], float] = time.monotonic) -> None:
        self._held = held
        self._clock = clock
        self._first: StreamDelta | None = None
        self._key = ""
        self._pieces: list[str] = []
        self._line_chars = 0
        self._reported_at: dict[str, float] = {}
        self._open_items: set[str] = set()

    @property
    def holding(self) -> bool:
        """Whether the latest delta is gathered rather than reported yet."""
        return self._first is not None

    def add(self, item: StreamDelta) -> list[HarnessEvent]:
        """Gather ``item``; return the rows now due, in stream order."""
        self._held.hold_new(item.item, self._open_items)
        self._open_items.add(item.item)
        return [
            row for piece in _pieces(item, self.MAX_LINE_CHARS) for row in self._add_piece(piece)
        ]

    def end(self, item: str, events: list[HarnessEvent]) -> list[HarnessEvent]:
        """``events``, of the line that ends ``item``, marked so if ``item`` streamed any delta."""
        if item not in self._open_items or not events:
            return events
        self._open_items.discard(item)
        first, *rest = events
        return [replace(first, payload={**first.payload, ENDED_STREAM: item}), *rest]

    def _add_piece(self, item: StreamDelta) -> list[HarnessEvent]:
        empty = with_delta(item.value, item.path, "")
        key = json.dumps(empty, sort_keys=True)
        added = _escaped_chars(item.delta)
        rows: list[HarnessEvent] = []
        if self._first is not None and (
            key != self._key or self._line_chars + added > self.MAX_LINE_CHARS
        ):
            rows.extend(self.flush())
        now = self._clock()
        if self._first is None:
            reported_at = self._reported_at.get(key)
            if reported_at is None or now - reported_at >= self.INTERVAL_S:
                self._held.hold_new(key, self._reported_at)
                self._reported_at[key] = now
                rows.append(item.row(item.value, item.line))
                return rows
            self._first, self._key = item, key
            self._pieces = [item.delta]
            self._line_chars = len(json.dumps(empty, separators=(",", ":"))) + added
            return rows
        self._pieces.append(item.delta)
        self._line_chars += added
        if now - self._reported_at[key] >= self.INTERVAL_S:
            rows.extend(self.flush())
        return rows

    def overdue(self) -> list[HarnessEvent]:
        """Report what is gathered if its time has come, though no line followed it."""
        if self._first is None or self._clock() - self._reported_at[self._key] < self.INTERVAL_S:
            return []
        return self.flush()

    def flush(self) -> list[HarnessEvent]:
        """Report whatever is gathered, as one row."""
        first = self._first
        if first is None:
            return []
        if len(self._pieces) == 1:
            value, line = first.value, first.line
        else:
            value = with_delta(first.value, first.path, "".join(self._pieces))
            line = json.dumps(value, separators=(",", ":"))
        self._reported_at[self._key] = self._clock()
        self._first, self._key, self._pieces, self._line_chars = None, "", [], 0
        return [first.row(value, line)]

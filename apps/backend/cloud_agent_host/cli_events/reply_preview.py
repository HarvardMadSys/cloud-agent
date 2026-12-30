"""Batch partial answer text into bounded-frequency preview reports."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import HeldOutput

if TYPE_CHECKING:
    from collections.abc import Callable


#: The ``protocol`` of a piece of an answer still being written. The complete ``message``
#: later replaces it under the same ``preview_id``.
REPLY_PREVIEW = "reply-preview"


@dataclass
class _PreviewStream:
    shown: str = ""
    pending: str = ""
    reported_at: float | None = None


class ReplyPreview:
    """Batch an answer's text into preview pieces while the model writes it.

    The first piece of an answer goes out at once, the rest at most once per
    :attr:`INTERVAL_S`: every piece is an HTTP write and a stored row. ``reset`` marks a
    delta that replaces the text shown so far instead of extending it.
    """

    INTERVAL_S = 0.2

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        """``clock`` replaces ``time.monotonic`` in tests."""
        self._clock = clock or time.monotonic
        self._streams: dict[str, _PreviewStream] = {}
        #: The previews with text that is not reported yet.
        self._waiting: set[str] = set()
        self._held = HeldOutput("unfinished answer")

    def add(self, preview_id: str, delta: str) -> dict[str, Any] | None:
        """Gather ``delta``; return a piece when one is due."""
        stream = self._stream(preview_id)
        self._held.change(added=delta)
        stream.pending += delta
        if not stream.pending:
            return None
        now = self._clock()
        if stream.reported_at is not None and now - stream.reported_at < self.INTERVAL_S:
            self._waiting.add(preview_id)
            return None
        return self._report(preview_id, stream, now)

    def grow_to(self, preview_id: str, text: str) -> dict[str, Any] | None:
        """The same, for a harness that resends the whole text so far."""
        stream = self._stream(preview_id)
        known = stream.shown + stream.pending
        if text.startswith(known):
            return self.add(preview_id, text[len(known) :])
        self._held.change(added=text, dropped=known)
        stream.shown, stream.pending, stream.reported_at = text, "", self._clock()
        self._waiting.discard(preview_id)
        return {"protocol": REPLY_PREVIEW, "preview_id": preview_id, "delta": text, "reset": True}

    def flush(self, preview_id: str) -> dict[str, Any] | None:
        """Report what is still gathered now, for text that is complete."""
        stream = self._streams.get(preview_id)
        if stream is None or not stream.pending:
            return None
        return self._report(preview_id, stream, self._clock())

    def overdue(self) -> list[dict[str, Any]]:
        """The gathered pieces whose time has come, though no text followed them."""
        if not self._waiting:
            return []
        now = self._clock()
        streams = [(preview_id, self._streams[preview_id]) for preview_id in self._waiting]
        return [
            self._report(preview_id, stream, now)
            for preview_id, stream in streams
            if stream.reported_at is None or now - stream.reported_at >= self.INTERVAL_S
        ]

    def finish(self, preview_id: str) -> None:
        """Forget a preview: its complete message has arrived."""
        self._waiting.discard(preview_id)
        stream = self._streams.pop(preview_id, None)
        if stream is not None:
            self._held.release(preview_id)
            self._held.change(added="", dropped=stream.shown + stream.pending)

    def clear(self) -> None:
        """Forget every preview, at a turn's end."""
        self._streams.clear()
        self._waiting.clear()
        self._held.clear()

    def _stream(self, preview_id: str) -> _PreviewStream:
        if preview_id not in self._streams:
            self._held.hold(preview_id)
            self._streams[preview_id] = _PreviewStream()
        return self._streams[preview_id]

    def _report(self, preview_id: str, stream: _PreviewStream, now: float) -> dict[str, Any]:
        self._waiting.discard(preview_id)
        delta, stream.pending = stream.pending, ""
        stream.shown += delta
        stream.reported_at = now
        return {"protocol": REPLY_PREVIEW, "preview_id": preview_id, "delta": delta}

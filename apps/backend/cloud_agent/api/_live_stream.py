"""What an event stream of a turn paces itself with."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent.workers.job_event_signal import JobEventSignal

# ``no-transform`` stops CDNs from buffering to compress; ``X-Accel-Buffering: no`` stops nginx.
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

#: How long a stream holds the rest of a page for a client that takes nothing.
PAGE_HELD_S = 5.0
#: How long a stream waits for its job's notification before it reads anyway.
IDLE_READ_S = 15.0
#: The clock a stream reads on while nothing listens for job events.
POLL_INTERVAL_S = 1.0
#: Two comment frames can be up to this plus ``IDLE_READ_S`` apart. The web client gives up a
#: stream that delivers nothing for 45 s (``STREAM_IDLE_TIMEOUT_MS``), so keep that sum well
#: under it.
KEEPALIVE_S = 15.0
#: After this many frames, or this many characters, a catch-up page lets the loop run other
#: work.
FRAMES_PER_BATCH = 50
CHARS_PER_BATCH = 1 << 20


class Pace:
    """Returns a stream to the loop between batches of one page's frames."""

    __slots__ = ("chars", "frames")

    def __init__(self) -> None:
        self.frames = self.chars = 0

    async def sent(self, frame: str) -> None:
        """Count ``frame``, and let other tasks run once a batch is full."""
        self.frames += 1
        self.chars += len(frame)
        if self.frames >= FRAMES_PER_BATCH or self.chars >= CHARS_PER_BATCH:
            self.frames = self.chars = 0
            await asyncio.sleep(0)


def taken(events: list[Any]) -> Iterator[Any]:
    """The events of a page, each let go as it is taken.

    Once ``PAGE_HELD_S`` pass without one, the rest is dropped and the iteration ends early: a
    client that stopped reading costs one frame, and the stream reads on from its cursor.
    """
    loop = asyncio.get_running_loop()
    while events:
        drop = loop.call_later(PAGE_HELD_S, events.clear)
        try:
            yield events.pop(0)
        finally:
            drop.cancel()


async def next_read(
    signal: JobEventSignal | None, woken: asyncio.Event | None, remaining: float
) -> None:
    """Wait for the job's notification, or the poll clock, never past ``remaining``."""
    if signal is None or woken is None:
        await asyncio.sleep(min(POLL_INTERVAL_S, remaining))
    else:
        await signal.wait(
            woken,
            min(IDLE_READ_S if signal.listening else POLL_INTERVAL_S, remaining),
        )

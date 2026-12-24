"""End the open streams and long polls of this process as soon as it is told to stop.

The server gives every open request ten seconds before the shutdown goes on. An event
stream or a waiting host would use all of them, and the port is closed meanwhile. Such
a request waits inside :meth:`StopNotice.ends_wait`; every other request keeps its time.
"""

from __future__ import annotations

import asyncio
import signal
import threading
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterator
    from types import FrameType


class ProcessStopping(Exception):
    """This process was told to stop, so the wait is over."""


class StopNotice:
    """Whether this process was told to stop, and the waits that end when it is."""

    def __init__(self) -> None:
        """Start with nothing waiting."""
        self.given = False
        #: When it was given, by the event loop's clock; kept after the block of
        #: `given_by_signals` has ended, for the shutdown that follows.
        self._given_at: float | None = None
        self._waits: set[asyncio.Timeout] = set()

    def give(self) -> None:
        """End every wait under way, and each later one before it starts."""
        self.given = True
        now = asyncio.get_running_loop().time()
        if self._given_at is None:
            self._given_at = now
        for wait in self._waits:
            wait.reschedule(now)
        self._waits.clear()

    def left_of(self, limit_s: float) -> float:
        """What is left of the ``limit_s`` that began with the notice; all of it without one."""
        if self._given_at is None:
            return limit_s
        return max(0.0, limit_s - (asyncio.get_running_loop().time() - self._given_at))

    @asynccontextmanager
    async def ends_wait(self) -> AsyncIterator[None]:
        """Run a block that is cancelled once the notice is given.

        Raises:
            ProcessStopping: the notice was given before the block, or during it.
        """
        if self.given:
            raise ProcessStopping
        try:
            async with asyncio.timeout(None) as wait:
                self._waits.add(wait)
                try:
                    yield
                finally:
                    self._waits.discard(wait)
        except TimeoutError:
            if not wait.expired():
                raise
            raise ProcessStopping from None

    @contextmanager
    def given_by_signals(self) -> Iterator[None]:
        """Give the notice on SIGTERM or SIGINT, for as long as the block runs.

        The handler the server installed runs as well, so the shutdown and what a second
        signal does stay the server's.
        """
        self._given_at = None
        if threading.current_thread() is not threading.main_thread():
            # Only the main thread may install a handler, and no signal reaches this one.
            yield
            return
        loop = asyncio.get_running_loop()
        installed = {
            number: (server, self._handler(loop, server))
            for number in (signal.SIGTERM, signal.SIGINT)
            if callable(server := signal.getsignal(number))
        }
        for number, (_, handler) in installed.items():
            signal.signal(number, handler)
        try:
            yield
        finally:
            for number, (server, handler) in installed.items():
                if signal.getsignal(number) is handler:
                    signal.signal(number, server)
            self.given = False

    def _handler(
        self, loop: asyncio.AbstractEventLoop, server: Callable[[int, FrameType | None], object]
    ) -> Callable[[int, FrameType | None], None]:
        def handle(number: int, frame: FrameType | None) -> None:
            loop.call_soon_threadsafe(self.give)
            server(number, frame)

        return handle


STOP_NOTICE = StopNotice()

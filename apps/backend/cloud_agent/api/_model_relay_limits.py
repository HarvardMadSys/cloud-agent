"""What the model relay holds at once: requests in flight, the bodies it read, and their decoding.

The MCP relay counts its own requests and bodies with the same :class:`RelayLimits`.

A request past a bound is answered at once, with a time to try again. Requests are counted
before the placeholder's turn is looked up or any body is read; body bytes until handed to the
provider. Per process and in memory, like ``api._stream_slots``: what is protected is this
process's memory and event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import multiprocessing
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from cloud_agent.domain.model_request import read_model_request

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable

    from cloud_agent.domain.model_request import ModelRequest

#: Requests one residency may have in flight: room for a CLI's ten or so subagents, a small
#: share of :data:`MAX_IN_FLIGHT`.
RESIDENCY_MAX_IN_FLIGHT = 32
#: Requests the process may have in flight: as many as it keeps connections to providers, so
#: that none waits for one.
MAX_IN_FLIGHT = 1000
#: The largest request body forwarded: the Messages API takes up to 32 MB.
MAX_BODY_BYTES = 32 * 1024 * 1024
#: Body bytes one residency may hold at once.
RESIDENCY_MAX_BODY_BYTES = 2 * MAX_BODY_BYTES
#: Body bytes the process may hold at once.
MAX_BODY_BYTES_HELD = 32 * MAX_BODY_BYTES
#: How long a body may take to arrive: carries the largest at about two megabits a second.
BODY_DEADLINE_S = 120.0
#: A body no larger is decoded on the event loop: about a millisecond at worst.
INLINE_READ_BYTES = 16 * 1024
#: How long the lane may spend on one body; the slowest shapes of the largest body decode in
#: under three seconds.
READ_DEADLINE_S = 30.0
#: Long enough for one of the residency's calls to end.
RETRY_AFTER_S = 5


class RelayBusy(Exception):
    """A request past one of the limits; ``message`` says which."""

    def __init__(self, message: str) -> None:
        """Say which limit the request would pass."""
        super().__init__(message)
        self.message = message


class ReadFailed(Exception):
    """The lane's process ended before it decoded a body, or could not be started."""


class ReadLane:
    """The one process large request bodies are decoded in, started when first needed.

    A process, not a thread: decoding JSON holds the interpreter lock, and a 32 MB body of empty
    arrays stopped the event loop for over a second. A body that needs more memory than the
    machine has ends that process, not the relay. It is handed one body at a time, so a body
    that ends it fails alone.
    """

    def __init__(
        self,
        *,
        reader: Callable[[bytes], ModelRequest] = read_model_request,
    ) -> None:
        """Start nothing until a body needs it; ``reader``, a module's own function, decodes."""
        self._executor: ProcessPoolExecutor | None = None
        self._deadline_s = READ_DEADLINE_S
        self._reader = reader
        # Made on the loop that first reads: a lock waited on is bound to it.
        self._turn: asyncio.Lock | None = None
        self._turn_loop: asyncio.AbstractEventLoop | None = None

    async def read(self, body: bytes) -> ModelRequest:
        """What the relay needs of ``body``, decoded in the lane's process."""
        async with self._turn_on(asyncio.get_running_loop()):
            executor = self._executor
            try:
                if executor is None:
                    executor = self._executor = ProcessPoolExecutor(
                        max_workers=1,
                        mp_context=multiprocessing.get_context("spawn"),
                        initializer=_lane_started,
                    )
                async with asyncio.timeout(self._deadline_s):
                    return await asyncio.get_running_loop().run_in_executor(
                        executor, self._reader, body
                    )
            except (BrokenExecutor, OSError, MemoryError, TimeoutError) as error:
                self._discard(executor)
                raise ReadFailed from error
            except asyncio.CancelledError:
                # Left decoding, the process would hold the next body behind it.
                self._discard(executor)
                raise

    def close(self) -> None:
        """End the lane's process, if one was started."""
        executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

    def _discard(self, executor: ProcessPoolExecutor | None) -> None:
        if executor is not None and self._executor is executor:
            self._executor = None
            _end(executor)

    def _turn_on(self, loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
        if self._turn is None or self._turn_loop is not loop:
            self._turn, self._turn_loop = asyncio.Lock(), loop
        return self._turn


def _end(executor: ProcessPoolExecutor) -> None:
    """End ``executor`` and its process now, even one still decoding."""
    for process in list((getattr(executor, "_processes", None) or {}).values()):
        with contextlib.suppress(OSError, ValueError):
            process.kill()
    executor.shutdown(wait=False, cancel_futures=True)


def _lane_started() -> None:
    """In the lane's process: be the one the kernel ends first if memory runs out."""
    with contextlib.suppress(OSError):
        Path("/proc/self/oom_score_adj").write_text("1000")


class _Residency:
    """One residency's share: its requests in flight, its body bytes and its turn in the lane."""

    __slots__ = ("held", "in_flight", "reading")

    def __init__(self) -> None:
        self.in_flight = 0
        self.held = 0
        self.reading = asyncio.Lock()


class RelaySlot:
    """One admitted request's place in the counts, given back exactly once."""

    __slots__ = ("_has_turn", "_held", "_key", "_limits", "_released", "_residency")

    def __init__(self, limits: RelayLimits, key: Hashable, residency: _Residency) -> None:
        """Record a request ``limits`` has already counted for ``key``."""
        self._limits = limits
        self._key = key
        self._residency = residency
        self._has_turn = False
        self._held = 0
        self._released = False

    async def take_turn(self) -> None:
        """Wait until no other request of the residency has the turn, then keep it to the end."""
        await self._residency.reading.acquire()
        self._has_turn = True

    def hold(self, size: int) -> None:
        """Count ``size`` bytes of this request's body as arrived, or refuse it."""
        more = size - self._held
        if more <= 0 or self._released:
            return
        if self._residency.held + more > self._limits.residency_body_bytes:
            raise RelayBusy(
                f"This task is already sending the {self._limits.name} relay as much as it may."
            )
        if self._limits.held + more > self._limits.body_bytes:
            raise RelayBusy(f"The {self._limits.name} relay is receiving as much as it can hold.")
        self._residency.held += more
        self._limits.held += more
        self._held = size

    def hold_more(self, size: int) -> None:
        """Count ``size`` bytes more than are counted now, or refuse them."""
        self.hold(self._held + size)

    async def read(self, body: bytes) -> ModelRequest:
        """What the relay needs of this request's ``body``."""
        if len(body) <= self._limits.inline_read_bytes:
            return read_model_request(body)
        async with self._residency.reading:
            return await self._limits.lane.read(body)

    def sent(self) -> None:
        """The body has been handed to the provider: it is no longer held here."""
        self._residency.held -= self._held
        self._limits.held -= self._held
        self._held = 0

    def release(self) -> None:
        """Give back the request's place and whatever of its body is still counted. Idempotent."""
        if self._released:
            return
        self.sent()
        self._released = True
        if self._has_turn:
            self._residency.reading.release()
        self._limits._leave(self._key, self._residency)

    def __del__(self) -> None:
        """Give the place back if the request ended without releasing it."""
        self.release()


class RelayLimits:
    """This process's requests in flight and body bytes held, in all and per residency."""

    def __init__(
        self,
        *,
        name: str = "model",
        per_residency: int = RESIDENCY_MAX_IN_FLIGHT,
        total: int = MAX_IN_FLIGHT,
        residency_body_bytes: int = RESIDENCY_MAX_BODY_BYTES,
        body_bytes: int = MAX_BODY_BYTES_HELD,
        inline_read_bytes: int = INLINE_READ_BYTES,
        lane: ReadLane | None = None,
    ) -> None:
        """Start with nothing in flight; a test passes smaller limits, or its own lane.

        ``name`` is the relay a refusal names.
        """
        self.name = name
        self.per_residency = per_residency
        self.total = total
        self.residency_body_bytes = residency_body_bytes
        self.body_bytes = body_bytes
        self.inline_read_bytes = inline_read_bytes
        self.lane = lane if lane is not None else ReadLane()
        self.in_flight = 0
        self.held = 0
        self._residencies: dict[Hashable, _Residency] = {}

    def admit(self, key: Hashable) -> RelaySlot:
        """Count one more request in flight for residency ``key``, or refuse it."""
        residency = self._residencies.get(key)
        if residency is not None and residency.in_flight >= self.per_residency:
            raise RelayBusy(
                f"This task already has {self.per_residency} {self.name} requests in flight."
            )
        if self.in_flight >= self.total:
            raise RelayBusy(
                f"The {self.name} relay has as many requests in flight as it can serve."
            )
        if residency is None:
            residency = self._residencies[key] = _Residency()
        residency.in_flight += 1
        self.in_flight += 1
        return RelaySlot(self, key, residency)

    def close(self) -> None:
        """End the lane's process; nothing else is held past a request."""
        self.lane.close()

    def _leave(self, key: Hashable, residency: _Residency) -> None:
        residency.in_flight -= 1
        self.in_flight -= 1
        if residency.in_flight <= 0 and self._residencies.get(key) is residency:
            del self._residencies[key]

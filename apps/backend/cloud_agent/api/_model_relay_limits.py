"""What the model relay holds at once: requests in flight, the bodies it read, and their decoding.

The relay is one process that every provided-model turn's requests pass
through, on one event loop. What a running turn's sandbox can make it hold is
bounded here, and a request past a bound is answered at once, with a time to
try again:

- **Requests in flight.** At most :data:`RESIDENCY_MAX_IN_FLIGHT` per
  residency and :data:`MAX_IN_FLIGHT` in all, counted from before the
  placeholder's turn is looked up until its answer has been relayed. A request
  past either is refused before its turn is looked up or any of its body is
  read.
- **Bodies read.** A body is counted as it arrives against
  :data:`RESIDENCY_MAX_BODY_BYTES` for its residency and
  :data:`MAX_BODY_BYTES_HELD` for the process, until it has been handed to
  the provider. One that would pass either is refused, and so is one that has
  not all arrived within :data:`BODY_DEADLINE_S`.
- **Decoding them.** A body larger than :data:`INLINE_READ_BYTES` is decoded
  in a process of its own (:class:`ReadLane`), one body at a time, and one per
  residency at a time. The bodies waiting for it wait here, not in the
  process's queue, so a process that ends, or that is ended for passing
  :data:`READ_DEADLINE_S`, costs only the body it was decoding.

Per process and in memory, like the event-stream ceiling
(``api._stream_slots``): what is protected is this process's memory and
event loop, and a count kept in shared storage would cost the very requests
it bounds. None of this is a budget: it bounds what the relay holds at once,
never how much any owner uses.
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

#: Requests one residency may have in flight. Claude Code runs several
#: subagents at once beside its own loop (ten at most, in the versions this was
#: written against), each with a model call open, and makes short calls of its
#: own beside them; the other CLIs make fewer. Thirty-two leaves room for all
#: of that, and keeps one sandbox to a small share of :data:`MAX_IN_FLIGHT`.
RESIDENCY_MAX_IN_FLIGHT = 32
#: Requests the process may have in flight: as many as it keeps connections to
#: providers (the relay's ``_UPSTREAM_LIMITS``), so that none waits for one.
#: One more would have waited out the pool's timeout and been answered 502; it
#: is answered 429 at once instead.
MAX_IN_FLIGHT = 1000
#: The largest request body read and forwarded. A model request carries the
#: whole conversation, images included, and the Messages API takes up to
#: 32 MB; other providers refuse smaller ones.
MAX_BODY_BYTES = 32 * 1024 * 1024
#: Body bytes one residency may hold at once: two of the largest. A body is
#: held only from its first byte until it is handed to the provider, so a
#: CLI's calls, which each send their body at once, rarely hold more than a
#: few megabytes together.
RESIDENCY_MAX_BODY_BYTES = 2 * MAX_BODY_BYTES
#: Body bytes the process may hold at once: thirty-two of the largest. Sixteen
#: residencies holding all they may are needed to reach it.
MAX_BODY_BYTES_HELD = 32 * MAX_BODY_BYTES
#: How long a body may take to arrive once its turn was admitted. An agent CLI
#: writes its request at once; two minutes carries the largest body at about
#: two megabits a second.
BODY_DEADLINE_S = 120.0
#: A body no larger is decoded on the event loop: about a millisecond, whatever
#: its shape, which is what the rest of a request costs the relay. A body of
#: text this size takes a tenth of that.
INLINE_READ_BYTES = 16 * 1024
#: How long the lane may spend on one body before its process is ended and the
#: body answered 503. The slowest shapes of the largest body (millions of
#: small objects, or of empty arrays) decode in under three seconds.
READ_DEADLINE_S = 30.0
#: Long enough for one of the residency's calls to end, or for a body read
#: meanwhile to be sent on.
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

    A process, not a thread. Decoding JSON holds the interpreter lock until
    what it builds is built, and freeing that holds it again: for 32 MB of
    empty arrays, a thread stopped the event loop for over a second, nearly as
    long as decoding on it. In a process the event loop goes on relaying
    answers meanwhile (under 30 ms at worst, handing the body over), and a body
    that needs more memory than the machine has ends that process, not the
    relay. One process: decoding takes many times a body's size, so one at a
    time bounds what is held.

    Bodies take turns here, on the event loop, and the process is handed one
    only once it has answered the last. Every body the process holds when it
    ends fails with it, so it never holds a body but the one it is decoding:
    a body that ends it, or that it is ended for taking past
    ``deadline_s``, fails alone, and the next body gets a new process.
    """

    def __init__(
        self,
        *,
        deadline_s: float = READ_DEADLINE_S,
        reader: Callable[[bytes], ModelRequest] = read_model_request,
    ) -> None:
        """Start nothing until a body needs it; ``reader``, a module's own function, decodes."""
        self._executor: ProcessPoolExecutor | None = None
        self._deadline_s = deadline_s
        self._reader = reader
        # Made on the loop that first reads: a lock waited on is bound to it.
        self._turn: asyncio.Lock | None = None
        self._turn_loop: asyncio.AbstractEventLoop | None = None

    async def read(self, body: bytes) -> ModelRequest:
        """What the relay needs of ``body``, decoded in the lane's process.

        Raises:
            ReadFailed: the process ended before it answered, or was ended
                for passing the deadline (it is started again for the next
                body), or could not be started.
        """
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
    """End ``executor`` and its process now, even one still decoding.

    Shutting down alone would leave a process past the deadline decoding, and
    holding the memory that takes, beside the one started for the next body.
    """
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

    __slots__ = ("_held", "_key", "_limits", "_released", "_residency")

    def __init__(self, limits: RelayLimits, key: Hashable, residency: _Residency) -> None:
        """Record a request ``limits`` has already counted for ``key``."""
        self._limits = limits
        self._key = key
        self._residency = residency
        self._held = 0
        self._released = False

    def hold(self, size: int) -> None:
        """Count ``size`` bytes of this request's body as arrived, or refuse it.

        Raises:
            RelayBusy: the residency or the process would hold more than it may.
        """
        more = size - self._held
        if more <= 0 or self._released:
            return
        if self._residency.held + more > self._limits.residency_body_bytes:
            raise RelayBusy("This task is already sending the model relay as much as it may.")
        if self._limits.held + more > self._limits.body_bytes:
            raise RelayBusy("The model relay is receiving as much as it can hold.")
        self._residency.held += more
        self._limits.held += more
        self._held = size

    async def read(self, body: bytes) -> ModelRequest:
        """What the relay needs of this request's ``body``.

        Decoded on the event loop when small, otherwise in the lane, where
        each residency has one body at a time: a sandbox cannot queue the
        lane full ahead of another's.

        Raises:
            ReadFailed: the lane's process could not decode it.
        """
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
        self._limits._leave(self._key, self._residency)

    def __del__(self) -> None:
        """Give the place back if the request ended without releasing it."""
        self.release()


class RelayLimits:
    """This process's requests in flight and body bytes held, in all and per residency."""

    def __init__(
        self,
        *,
        per_residency: int = RESIDENCY_MAX_IN_FLIGHT,
        total: int = MAX_IN_FLIGHT,
        residency_body_bytes: int = RESIDENCY_MAX_BODY_BYTES,
        body_bytes: int = MAX_BODY_BYTES_HELD,
        inline_read_bytes: int = INLINE_READ_BYTES,
        lane: ReadLane | None = None,
    ) -> None:
        """Start with nothing in flight; a test passes smaller limits, or its own lane."""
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
        """Count one more request in flight for residency ``key``, or refuse it.

        Raises:
            RelayBusy: the residency, or the process, has as many as it may.
        """
        residency = self._residencies.get(key)
        if residency is not None and residency.in_flight >= self.per_residency:
            raise RelayBusy(f"This task already has {self.per_residency} model requests in flight.")
        if self.in_flight >= self.total:
            raise RelayBusy("The model relay has as many requests in flight as it can serve.")
        if residency is None:
            residency = self._residencies[key] = _Residency()
        residency.in_flight += 1
        self.in_flight += 1
        return RelaySlot(self, key, residency)

    def residency_in_flight(self, key: Hashable) -> int:
        """How many requests residency ``key`` has in flight."""
        residency = self._residencies.get(key)
        return 0 if residency is None else residency.in_flight

    def close(self) -> None:
        """End the lane's process; nothing else is held past a request."""
        self.lane.close()

    def _leave(self, key: Hashable, residency: _Residency) -> None:
        residency.in_flight -= 1
        self.in_flight -= 1
        if residency.in_flight <= 0 and self._residencies.get(key) is residency:
            del self._residencies[key]


__all__ = [
    "BODY_DEADLINE_S",
    "INLINE_READ_BYTES",
    "MAX_BODY_BYTES",
    "MAX_BODY_BYTES_HELD",
    "MAX_IN_FLIGHT",
    "READ_DEADLINE_S",
    "RESIDENCY_MAX_BODY_BYTES",
    "RESIDENCY_MAX_IN_FLIGHT",
    "RETRY_AFTER_S",
    "ReadFailed",
    "ReadLane",
    "RelayBusy",
    "RelayLimits",
    "RelaySlot",
]

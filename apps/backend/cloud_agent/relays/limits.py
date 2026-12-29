"""What the model relay holds at once: requests in flight, the bodies it read, and their decoding.

The MCP relay counts its own requests and bodies with the same :class:`RelayLimits`.

A request past a bound is answered at once, with a time to try again. Requests are counted
before the placeholder's turn is looked up or any body is read; body bytes until handed to the
provider. Per process and in memory, like ``api._stream_slots``: what is protected is this
process's memory and event loop.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import TYPE_CHECKING

from cloud_agent.application.process_lane import LaneFailed as ReadFailed, ProcessLane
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
#: A larger body is decoded in a lane of its own, so another residency's usual ones never wait for
#: it. The slowest shapes of a body this size decode in under half a second.
LARGE_READ_BYTES = 4 * 1024 * 1024
#: How long the lane may spend on one body; the slowest shapes of the largest body decode in
#: under three seconds.
READ_DEADLINE_S = 30.0
#: Long enough for one of the residency's calls to end.
RETRY_AFTER_S = 5


__all__ = ["ReadFailed", "ReadLane", "RelayBusy", "RelayLimits", "RelaySlot"]


class RelayBusy(Exception):
    """A request past one of the limits; ``message`` says which."""

    def __init__(self, message: str) -> None:
        """Say which limit the request would pass."""
        super().__init__(message)
        self.message = message


class ReadLane(ProcessLane["bytes", "ModelRequest"]):
    """One process request bodies are decoded in, one at a time, started when first needed.

    A process, not a thread: decoding JSON holds the interpreter lock, and a 32 MB body of empty
    arrays stopped the event loop for over a second.
    """

    def __init__(
        self,
        *,
        reader: Callable[[bytes], ModelRequest] = read_model_request,
    ) -> None:
        """Start nothing until a body needs it; ``reader``, a module's own function, decodes."""
        super().__init__(reader, deadline_s=READ_DEADLINE_S)

    async def read(self, body: bytes) -> ModelRequest:
        """What the relay needs of ``body``, decoded in the lane's process."""
        return await self.run(body)


class _Residency:
    """One residency's share: its requests in flight, its body bytes and its turn in the lane."""

    __slots__ = ("held", "in_flight", "reading")

    def __init__(self) -> None:
        self.in_flight = 0
        self.held = 0
        self.reading = asyncio.Lock()


class RelaySlot:
    """One admitted request's place in the counts, given back exactly once."""

    __slots__ = ("_has_turn", "_held", "_key", "_limits", "_person", "_released", "_residency")

    def __init__(
        self, limits: RelayLimits, key: Hashable, residency: _Residency, person: str | None
    ) -> None:
        """Record a request ``limits`` has already counted for ``key`` and ``person``."""
        self._person = person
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
        limits = self._limits
        lane = limits.lane if len(body) <= limits.large_read_bytes else limits.large_lane
        async with self._residency.reading:
            return await lane.read(body)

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
        self._limits._leave(self._key, self._residency, self._person)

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
        per_person: int | None = None,
        residency_body_bytes: int = RESIDENCY_MAX_BODY_BYTES,
        body_bytes: int = MAX_BODY_BYTES_HELD,
        inline_read_bytes: int = INLINE_READ_BYTES,
        large_read_bytes: int = LARGE_READ_BYTES,
        lane: ReadLane | None = None,
        large_lane: ReadLane | None = None,
    ) -> None:
        """Start with nothing in flight; a test passes smaller limits, or its own lanes.

        ``name`` is the relay a refusal names.
        """
        self.name = name
        self.per_residency = per_residency
        self.total = total
        self.per_person = per_person
        self.residency_body_bytes = residency_body_bytes
        self.body_bytes = body_bytes
        self.inline_read_bytes = inline_read_bytes
        self.large_read_bytes = large_read_bytes
        self.lane = lane if lane is not None else ReadLane()
        self.large_lane = large_lane if large_lane is not None else ReadLane()
        self.in_flight = 0
        self.held = 0
        self._residencies: dict[Hashable, _Residency] = {}
        self._people: Counter[str] = Counter()

    def admit(self, key: Hashable, *, person: str | None = None) -> RelaySlot:
        """Count one more request in flight for residency ``key`` of ``person``, or refuse it."""
        residency = self._residencies.get(key)
        if residency is not None and residency.in_flight >= self.per_residency:
            raise RelayBusy(
                f"This task already has {self.per_residency} {self.name} requests in flight."
            )
        if (
            person is not None
            and self.per_person is not None
            and self._people[person] >= self.per_person
        ):
            raise RelayBusy(
                f"Your tasks already have {self.per_person} {self.name} requests in flight together."
            )
        if self.in_flight >= self.total:
            raise RelayBusy(
                f"The {self.name} relay has as many requests in flight as it can serve."
            )
        if residency is None:
            residency = self._residencies[key] = _Residency()
        residency.in_flight += 1
        self.in_flight += 1
        if person is not None:
            self._people[person] += 1
        return RelaySlot(self, key, residency, person)

    def close(self) -> None:
        """End the lanes' processes; nothing else is held past a request."""
        self.lane.close()
        self.large_lane.close()

    def _leave(self, key: Hashable, residency: _Residency, person: str | None) -> None:
        residency.in_flight -= 1
        self.in_flight -= 1
        if person is not None:
            self._people[person] -= 1
            if not self._people[person]:
                del self._people[person]
        if residency.in_flight <= 0 and self._residencies.get(key) is residency:
            del self._residencies[key]

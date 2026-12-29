"""What one relay holds at once: its requests in flight, and the bodies it read.

A request past a bound is answered at once, with a time to try again: none waits for a place. Each
relay names its own bounds, and takes a place before it reads any of a body. Per process and in
memory, like ``api._stream_slots``: what is protected is this process's memory and event loop.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Hashable

#: Requests one residency may have in flight: room for a CLI's ten or so subagents, a small
#: share of :data:`MAX_IN_FLIGHT`.
RESIDENCY_MAX_IN_FLIGHT = 32
#: Requests the process may have in flight: as many as it keeps connections upstream, so that none
#: waits for one.
MAX_IN_FLIGHT = 1000
#: Body bytes one residency may hold at once: two of the largest that the model relay takes.
RESIDENCY_MAX_BODY_BYTES = 64 * 1024 * 1024
#: Body bytes the process may hold at once.
MAX_BODY_BYTES_HELD = 1024 * 1024 * 1024
#: Long enough for one of the residency's requests to end.
RETRY_AFTER_S = 5


class RelayBusy(Exception):
    """A request past one of the limits; ``message`` says which."""

    def __init__(self, message: str) -> None:
        """Say which limit the request would pass."""
        super().__init__(message)
        self.message = message


class _Residency:
    """One residency's share: its requests in flight, its body bytes, and whose turn it is."""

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

    @property
    def alone(self) -> asyncio.Lock:
        """What one request of the residency holds at a time, as :meth:`take_turn` does."""
        return self._residency.reading

    def sent(self) -> None:
        """The body has been handed on: it is no longer held here."""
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
        name: str,
        per_residency: int = RESIDENCY_MAX_IN_FLIGHT,
        total: int = MAX_IN_FLIGHT,
        per_person: int | None = None,
        residency_body_bytes: int = RESIDENCY_MAX_BODY_BYTES,
        body_bytes: int = MAX_BODY_BYTES_HELD,
    ) -> None:
        """Start with nothing in flight; ``name`` is the relay a refusal names."""
        self.name = name
        self.per_residency = per_residency
        self.total = total
        self.per_person = per_person
        self.residency_body_bytes = residency_body_bytes
        self.body_bytes = body_bytes
        self.in_flight = 0
        self.held = 0
        self._residencies: dict[Hashable, _Residency] = {}
        self._people: Counter[str] = Counter()

    def admit(self, key: Hashable, *, person: str | None = None) -> RelaySlot:
        """Count one more request in flight for residency ``key`` of ``person``, or refuse it."""
        if self.in_flight_of(key) >= self.per_residency:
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
        return self._take(key, person)

    def in_flight_of(self, key: Hashable) -> int:
        """How many requests residency ``key`` has in flight."""
        residency = self._residencies.get(key)
        return 0 if residency is None else residency.in_flight

    def _take(self, key: Hashable, person: str | None) -> RelaySlot:
        residency = self._residencies.get(key)
        if residency is None:
            residency = self._residencies[key] = _Residency()
        residency.in_flight += 1
        self.in_flight += 1
        if person is not None:
            self._people[person] += 1
        return RelaySlot(self, key, residency, person)

    def _leave(self, key: Hashable, residency: _Residency, person: str | None) -> None:
        residency.in_flight -= 1
        self.in_flight -= 1
        if person is not None:
            self._people[person] -= 1
            if not self._people[person]:
                del self._people[person]
        if residency.in_flight <= 0 and self._residencies.get(key) is residency:
            del self._residencies[key]

"""The host-wide capture slots every archive, checkpoint and restore shares."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: How often a waiting capture may be overtaken before it goes next.
MAX_OVERTAKEN = 2


class CaptureGate:
    """The host's capture slots, handed first to work a person is waiting on.

    A waiting ``urgent`` capture goes before any other; within each kind the earliest goes first. A
    capture overtaken ``MAX_OVERTAKEN`` times goes next regardless, so a stream of new chats cannot
    starve a stop's final archive.

    One urgent capture may also spool beside the ``capacity`` others while the worst cases of all of
    them (``spool_bytes`` each) fit ``spool_budget_bytes``, and what ``free_bytes`` says the disk
    can take. It overtakes nobody waiting for the others.

    A capture nobody waits for may say how it ``gives_way``. It is told to when another has to wait
    for a slot, and not when one is admitted beside it.
    """

    def __init__(
        self,
        capacity: int = 1,
        *,
        spool_budget_bytes: int = 0,
        free_bytes: Callable[[], int] | None = None,
    ) -> None:
        self._free = capacity
        self._spool_budget_bytes = spool_budget_bytes
        self._free_bytes = free_bytes
        self._spooling: list[CaptureWaiter] = []
        self._waiting: list[CaptureWaiter] = []
        self._changed = threading.Condition()

    def acquire(
        self,
        *,
        timeout: float | None = None,
        urgent: bool = False,
        spool_bytes: int = 0,
        gives_way: Callable[[], None] | None = None,
    ) -> CaptureWaiter | None:
        """Take a slot once this capture is next, or return ``None`` at the timeout.

        ``spool_bytes`` is the most this capture can spool at once. ``gives_way`` is called, at once
        and with the gate held, when another capture waits while this one has a slot.
        """
        waiter = CaptureWaiter(urgent=urgent, spool_bytes=spool_bytes, gives_way=gives_way)
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._changed:
            self._waiting.append(waiter)
            try:
                while not self._admit(waiter):
                    for held in self._spooling:
                        if held.gives_way is not None:
                            held.gives_way()
                    remaining = None if deadline is None else deadline - time.monotonic()
                    if remaining is not None and remaining <= 0:
                        return None
                    self._changed.wait(remaining)
                self._spooling.append(waiter)
                return waiter
            finally:
                self._waiting.remove(waiter)
                self._changed.notify_all()

    def release(self, slot: CaptureWaiter) -> None:
        """Return ``slot``; raises when it is not held."""
        with self._changed:
            if slot not in self._spooling:
                raise ValueError("capture gate released too many times")
            self._spooling.remove(slot)
            if not slot.beside:
                self._free += 1
            self._changed.notify_all()

    def reserved_beside(self, slot: CaptureWaiter) -> int:
        """The most every other running capture can spool."""
        with self._changed:
            return sum(held.spool_bytes for held in self._spooling if held is not slot)

    def _admit(self, waiter: CaptureWaiter) -> bool:
        if self._free and self._next() is waiter:
            self._free -= 1
            for earlier in self._waiting[: self._waiting.index(waiter)]:
                earlier.overtaken += 1
            return True
        if (
            self._spool_budget_bytes > 0
            and waiter.urgent
            and waiter is next(each for each in self._waiting if each.urgent)
            and not any(held.beside for held in self._spooling)
            and self._fits(sum(held.spool_bytes for held in self._spooling) + waiter.spool_bytes)
        ):
            waiter.beside = True
            return True
        return False

    def _fits(self, spool_bytes: int) -> bool:
        return spool_bytes <= self._spool_budget_bytes and (
            self._free_bytes is None or spool_bytes <= self._free_bytes()
        )

    def _next(self) -> CaptureWaiter:
        for waiter in self._waiting:
            if waiter.overtaken >= MAX_OVERTAKEN:
                return waiter
        return next((waiter for waiter in self._waiting if waiter.urgent), self._waiting[0])


@dataclass(eq=False)
class CaptureWaiter:
    """One capture waiting for a slot, then holding it. Identity tells two apart."""

    urgent: bool
    spool_bytes: int = 0
    overtaken: int = 0
    #: Holds the urgent place beside the shared slots, not one of them.
    beside: bool = False
    gives_way: Callable[[], None] | None = None

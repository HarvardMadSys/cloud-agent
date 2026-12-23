"""The stopped sandboxes whose final archive a full disk had no room for.

Building an archive takes most of the free space while it runs, so the host builds one of them again
at a time: after a delay that grows with each build that fails, or once the disk has clearly more
room than that sandbox had. This is kept in memory: a restarted Sandbox Manager tries each of them
once and starts again.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

#: How long the host waits after each such build in a row; the last delay repeats.
NO_SPACE_RETRY_DELAYS_S: Final = (60.0, 300.0, 600.0)
#: How much more must be free than a final's last build had for the next one not to wait.
NO_SPACE_RETRY_GROWTH_BYTES: Final = 256 << 20
#: How long after a build failed in its turn the next may start because more is free.
NO_SPACE_GROWTH_DELAY_S: Final = 60.0
#: How long until another build of the same sandbox is reported.
NO_SPACE_REPORT_INTERVAL_S: Final = 3600.0


@dataclass
class _Wait:
    reported_at: float
    #: The most free space with which it had a turn or its build failed. A stopped container does
    #: not change, so more is needed to give it another chance before the others.
    too_little: int


class FinalSpaceWaits:
    """Which finals wait for disk space, by container id, and when the next one is built."""

    def __init__(
        self, *, free_bytes: Callable[[], int], clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._free_bytes = free_bytes
        self._clock = clock
        self._lock = threading.Lock()
        #: The one that had its turn longest ago comes first.
        self._waits: dict[str, _Wait] = {}
        #: Whose build the host waits for, until ``_retry_at`` at the latest.
        self._turn: str | None = None
        self._failures = 0
        self._retry_at = 0.0
        self._growth_from = 0.0

    def failed(self, container_id: str, free_bytes: int) -> bool:
        """Record a build for which ``free_bytes`` was too little; ``True`` when to report one.

        Only the build whose turn it was moves the next turn. Another stop that finds the disk full
        would otherwise keep the waiting ones from theirs.
        """
        with self._lock:
            now = self._clock()
            if not self._waits:
                self._failures = 0
            if container_id == self._turn:
                self._growth_from = now + NO_SPACE_GROWTH_DELAY_S
            if not self._waits or container_id == self._turn:
                self._turn = None
                self._failures += 1
                self._retry_at = now + self._delay_locked()
            wait = self._waits.get(container_id)
            if wait is None:
                self._waits[container_id] = _Wait(now, free_bytes)
                return True
            wait.too_little = max(wait.too_little, free_bytes)
            if now - wait.reported_at < NO_SPACE_REPORT_INTERVAL_S:
                return False
            wait.reported_at = now
            return True

    def finished(self, container_id: str) -> None:
        """Forget a final that was stored or skipped; the next one need not wait."""
        with self._lock:
            if self._waits.pop(container_id, None) is not None:
                self._turn = None
                self._failures = 0
                self._retry_at = self._clock()

    def held(self, container_ids: Collection[str]) -> frozenset[str]:
        """Which of the host's containers a reconciliation leaves alone.

        Once a build is due this gives the turn to one of the waiting finals, by leaving it out.
        """
        with self._lock:
            self._waits = {
                container_id: wait
                for container_id, wait in self._waits.items()
                if container_id in container_ids
            }
            turn = self._give_turn_locked()
            return frozenset(self._waits.keys() - {turn})

    def _give_turn_locked(self) -> str | None:
        """Choose the final to build now, if one may be, and put it behind the others."""
        now = self._clock()
        due = now >= self._retry_at
        may_grow = self._turn not in self._waits and now >= self._growth_from
        if not self._waits or not (due or may_grow):
            return None
        free = self._free_bytes()
        turn = self._next_locked(free, due=due)
        if turn is None:
            return None
        wait = self._waits.pop(turn)
        # Its build can fail without a word here, as when the upload does.
        wait.too_little = max(wait.too_little, free)
        self._waits[turn] = wait
        self._turn = turn
        self._retry_at = now + self._delay_locked()
        return turn

    def _next_locked(self, free: int, *, due: bool) -> str | None:
        """First one that had no chance yet with the space there is."""
        if due:
            # The first of equals: the one that had its turn longest ago.
            return min(self._waits, key=lambda each: free <= self._waits[each].too_little)
        for container_id, wait in self._waits.items():
            if free >= wait.too_little + NO_SPACE_RETRY_GROWTH_BYTES:
                return container_id
        return None

    def _delay_locked(self) -> float:
        return NO_SPACE_RETRY_DELAYS_S[
            min(max(self._failures, 1), len(NO_SPACE_RETRY_DELAYS_S)) - 1
        ]

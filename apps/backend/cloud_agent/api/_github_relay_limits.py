"""How many requests the GitHub relay has at GitHub at once, per caller and in all.

Every running turn's git and ``gh`` share one pool of connections, and a request
holds one until its answer has been relayed. Requests without a placeholder
arrive through the hosts' tunnels and name no caller, so together they get one
bound that leaves room for residencies. Per process and in memory: what is
protected is this process's pool.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Hashable


#: Requests one residency may have at GitHub at once: room for a sixteen-job
#: fetch beside a few other commands, and about three percent of the pool.
CALLER_MAX_IN_FLIGHT = 32
#: Requests with no placeholder, from every sandbox together: half the pool.
UNATTRIBUTED_MAX_IN_FLIGHT = 500
#: Requests at GitHub at once in all: as many as the pool keeps connections.
MAX_IN_FLIGHT = 1000
#: Refused pushes of one chat, and of all, whose rest is read at once before they are answered.
CALLER_MAX_REFUSED_PUSHES = 4
MAX_REFUSED_PUSHES = 100
#: Long enough for one of the caller's requests to end.
RETRY_AFTER_S = 5

#: The one key every request without a placeholder is counted under.
_UNATTRIBUTED = "unattributed"


class RelayBusy(Exception):
    """A request past one of the bounds, with what its caller is told."""


class RelaySlot:
    """One request's place at GitHub, given back once its answer has been relayed."""

    def __init__(self, limits: RelayLimits, key: Hashable) -> None:
        """Hold the place ``limits`` counted for ``key``."""
        self._limits = limits
        self._key = key
        self._released = False

    def release(self) -> None:
        """Give the place back. Idempotent."""
        if self._released:
            return
        self._released = True
        self._limits._leave(self._key)

    def __del__(self) -> None:
        """Give the place back if the request ended without releasing it."""
        self.release()


class RelayLimits:
    """This process's requests at GitHub, per caller, unattributed and in all."""

    def __init__(
        self,
        *,
        per_caller: int = CALLER_MAX_IN_FLIGHT,
        unattributed: int = UNATTRIBUTED_MAX_IN_FLIGHT,
        total: int = MAX_IN_FLIGHT,
    ) -> None:
        """Start with nothing in flight; a test passes smaller bounds."""
        self.per_caller = per_caller
        self.unattributed = unattributed
        self.total = total
        self.in_flight = 0
        self._held: dict[Hashable, int] = {}

    def admit(self, caller: Hashable | None) -> RelaySlot:
        """Count one more request at GitHub for ``caller`` (``None``: unattributed), or refuse it."""
        key = _UNATTRIBUTED if caller is None else ("residency", caller)
        held = self._held.get(key, 0)
        if caller is None and held >= self.unattributed:
            raise RelayBusy(
                "The GitHub relay is already forwarding as many requests without a "
                "session credential as it may. Try again shortly."
            )
        if caller is not None and held >= self.per_caller:
            raise RelayBusy(
                f"This chat already has {self.per_caller} requests at GitHub. "
                "Try again when one of them ends."
            )
        if self.in_flight >= self.total:
            raise RelayBusy(
                "The GitHub relay is forwarding as many requests as it can. Try again shortly."
            )
        self._held[key] = held + 1
        self.in_flight += 1
        return RelaySlot(self, key)

    def held(self, caller: Hashable | None) -> int:
        """How many requests ``caller`` (``None``: the unattributed ones) has at GitHub."""
        return self._held.get(_UNATTRIBUTED if caller is None else ("residency", caller), 0)

    def _leave(self, key: Hashable) -> None:
        self.in_flight -= 1
        remaining = self._held.get(key, 0) - 1
        if remaining > 0:
            self._held[key] = remaining
        else:
            self._held.pop(key, None)

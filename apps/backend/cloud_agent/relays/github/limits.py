"""How many requests the GitHub relay has at GitHub at once, for each chat and in all.

Every running turn's git and ``gh`` share one pool of connections, and a request holds one until
its answer has been relayed. Requests without a placeholder arrive through the hosts' tunnels and
name no chat, so together they get one bound that leaves room for residencies. The bodies held are
small, and follow from the requests: a push is not held.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.relays.limits import (
    MAX_IN_FLIGHT,
    RESIDENCY_MAX_IN_FLIGHT,
    RelayBusy,
    RelayLimits,
)

if TYPE_CHECKING:
    from collections.abc import Hashable

    from cloud_agent.relays.limits import RelaySlot

#: Requests with no placeholder, from every sandbox together: half the pool.
UNATTRIBUTED_MAX_IN_FLIGHT = 500
#: Refused pushes of one chat, and of all, whose rest is read at once before they are answered.
CHAT_MAX_REFUSED_PUSHES = 4
MAX_REFUSED_PUSHES = 100


class GitHubLimits(RelayLimits):
    """The GitHub relay's bounds, in its own words: git and ``gh`` print what they are told."""

    def __init__(
        self,
        *,
        per_residency: int = RESIDENCY_MAX_IN_FLIGHT,
        unattributed: int = UNATTRIBUTED_MAX_IN_FLIGHT,
        total: int = MAX_IN_FLIGHT,
    ) -> None:
        """Start with nothing in flight; a test passes smaller bounds."""
        super().__init__(name="GitHub", per_residency=per_residency, total=total)
        self.unattributed = unattributed

    def admit(self, key: Hashable | None, *, person: str | None = None) -> RelaySlot:
        """Count one more request for residency ``key`` (``None``: unattributed), or refuse it."""
        in_flight = self.in_flight_of(key)
        if key is None and in_flight >= self.unattributed:
            raise RelayBusy(
                "The GitHub relay is already forwarding as many requests without a "
                "session credential as it may. Try again shortly."
            )
        if key is not None and in_flight >= self.per_residency:
            raise RelayBusy(
                f"This chat already has {self.per_residency} requests at GitHub. "
                "Try again when one of them ends."
            )
        if self.in_flight >= self.total:
            raise RelayBusy(
                "The GitHub relay is forwarding as many requests as it can. Try again shortly."
            )
        return self._take(key, person)

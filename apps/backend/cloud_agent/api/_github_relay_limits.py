"""How many requests the GitHub relay has at GitHub at once, per caller and in all.

Every running turn's git and ``gh`` share the relay's one pool of connections
to GitHub (``github_relay._UPSTREAM_LIMITS``). A request holds one of them until
GitHub's answer has been relayed to its end, so a caller that keeps answers
open, or reads them slowly, keeps those connections from every other turn.
That is bounded here. A request past a bound is answered 429 at once, with a
time to try again, rather than waiting out the pool's timeout to be answered
502:

- **Per caller.** A request that presents a residency's placeholder is that
  residency's, whatever the relay then does with it: at most
  :data:`CALLER_MAX_IN_FLIGHT` at once.
- **Unattributed.** A request with no placeholder names no caller the relay can
  tell from another: they all arrive through the hosts' tunnels. That is git's
  first request to any repository, every request about a public one, and every
  request with a token the sandbox brought itself. Together they may hold
  :data:`UNATTRIBUTED_MAX_IN_FLIGHT`, so they can never take the connections a
  residency's own requests need.
- **In all.** :data:`MAX_IN_FLIGHT`, the pool's size, so that no request waits
  for a connection.

Per process and in memory, as the model relay's bounds are
(``api._model_relay_limits``): what is protected is this process's pool. None
of this is a budget: it bounds what the relay holds at once, never how much
anyone uses.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Hashable

#: Requests one residency may have at GitHub at once. git sends one request at
#: a time per process. A fetch of several remotes or submodules runs up to
#: ``fetch.parallel`` or ``submodule.fetchJobs`` processes side by side, an
#: agent may run a few commands at once, and some ``gh`` commands send a handful
#: of requests together. Thirty-two leaves room for a sixteen-job fetch beside
#: all of that, and keeps one residency to about three percent of the pool.
CALLER_MAX_IN_FLIGHT = 32
#: Requests with no placeholder, from every sandbox together: half the pool,
#: room for hundreds of anonymous clones at once, and the other half kept for
#: requests that name their residency.
UNATTRIBUTED_MAX_IN_FLIGHT = 500
#: Requests at GitHub at once in all: as many as the pool keeps connections.
MAX_IN_FLIGHT = 1000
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
        """Count one more request at GitHub for ``caller``, or refuse it.

        ``caller`` is the residency a placeholder named, or ``None`` for a
        request that presented none.

        Raises:
            RelayBusy: the caller, the unattributed requests or the process
                already have as many as they may.
        """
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


__all__ = [
    "CALLER_MAX_IN_FLIGHT",
    "MAX_IN_FLIGHT",
    "RETRY_AFTER_S",
    "UNATTRIBUTED_MAX_IN_FLIGHT",
    "RelayBusy",
    "RelayLimits",
    "RelaySlot",
]

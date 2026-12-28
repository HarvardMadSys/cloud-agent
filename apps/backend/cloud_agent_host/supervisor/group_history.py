"""What a host remembers of one group's workspace history, changed only under the lock."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_state import _Member

#: The programs an environment's start script left running, among what may change the workspace.
SERVICES = "environment services"
#: After this many captures in a row that made no point, none is tried for :data:`RETRY_S`.
MOST_MISSES = 3
RETRY_S = 600.0


@dataclass
class GroupHistory:
    """What this host knows of one group's history. Losing it costs one more capture."""

    #: How many points to keep, as the last run asked; none once that run's end is saved.
    most_points: int = 0
    #: Raised whenever something may have changed the workspace.
    uses: int = 0
    #: What may be changing it now: terminals and requests by their tokens, the members whose runs
    #: left commands in the background, and :data:`SERVICES`.
    changing: set[str] = field(default_factory=set)
    #: The point of the workspace as it is now, unless :attr:`uses` moved on from ``point_uses``.
    point: str | None = None
    point_uses: int = -1
    container_id: str | None = None
    #: A program of the history runs. One at a time: a second would find the history locked.
    running: bool = False
    #: Captures in a row that made no point, and when the next one may be tried after too many.
    misses: int = 0
    retry_at: float = 0.0
    #: The last restore's request and answer, for a repeat of it.
    last_restore: tuple[str, dict[str, Any]] | None = None
    #: Restores whose end the control plane may not know, by request, and those it knows of that the
    #: program still has to be told of.
    unconfirmed: dict[str, dict[str, Any]] = field(default_factory=dict)
    confirmed: set[str] = field(default_factory=set)
    #: The time that ``unconfirmed`` covers (:class:`.workspace_history.ended.Heard`), as the program
    #: said it, and the container it ran in.
    heard: tuple[str, dict[str, Any]] | None = None
    #: The member and the lease whose run brings the control plane some of them.
    bringing: list[tuple[_Member, str, frozenset[str]]] = field(default_factory=list)
    #: Until when, on the host's clock in nanoseconds, this container's files are an exact copy of
    #: ones the history knows, while it has not looked at the copy itself.
    copied_at: int | None = None
    #: Whether a point was ever made in this container, as far as this host knows.
    begun: bool = False

    def ended(
        self,
        restores: list[dict[str, Any]],
        confirmed: list[str],
        *,
        heard: dict[str, Any],
        container_id: str,
    ) -> None:
        """Note the program's own list, which it gave knowing that these are ``confirmed``."""
        self.heard = (container_id, heard)
        self.confirmed.difference_update(confirmed)
        self.unconfirmed = {
            restore["id"]: restore for restore in restores if restore["id"] not in self.confirmed
        }

    def covers(self, container_id: str) -> dict[str, Any] | None:
        """The time that the restores of :meth:`bring` cover, if this container said one."""
        if self.heard is None or self.heard[0] != container_id:
            return None
        return self.heard[1]

    def bring(self, member: _Member) -> list[dict[str, Any]]:
        """The restores that the member's run is to tell the control plane of.

        It has told of them once its prompt was sent: the turn's admission comes before that.
        """
        waiting = []
        for bringer, lease, requests in self.bringing:
            if bringer.prompted_lease == lease:
                self.confirmed |= requests & self.unconfirmed.keys()
                for request in requests:
                    self.unconfirmed.pop(request, None)
            elif bringer.lease_token == lease:
                waiting.append((bringer, lease, requests))
        if self.unconfirmed and member.lease_token is not None:
            waiting.append((member, member.lease_token, frozenset(self.unconfirmed)))
        self.bringing = waiting
        return list(self.unconfirmed.values())

    def use(self) -> None:
        """Note that something may have changed the workspace; the lock is held."""
        self.uses += 1

    def opened(self, token: str) -> None:
        """Note that a terminal or a request may change the workspace until it is closed."""
        self.changing.add(token)
        self.use()

    def closed(self, token: str) -> None:
        """Note the end of what :meth:`opened` noted, if it did."""
        if token in self.changing:
            self.changing.discard(token)
            self.use()

    def container_stopped(self) -> None:
        """Note that every program of the container ended, each of which may have written last."""
        self.changing.clear()
        self.use()

    def missed(self, now: float) -> None:
        """Note a capture that made no point. After :data:`MOST_MISSES` the next has to wait."""
        self.misses += 1
        if self.misses >= MOST_MISSES:
            self.misses = 0
            self.retry_at = now + RETRY_S

    def current(self, container_id: str) -> str | None:
        """The point of the workspace as it is now, if there is one."""
        known = self.point_uses == self.uses and self.container_id == container_id
        return self.point if known and not self.changing else None

    def saved(self, point: str | None, uses: int, container_id: str) -> None:
        """Note the point of the workspace as it was at ``uses``."""
        self.point, self.point_uses, self.container_id = point, uses, container_id
        self.begun, self.misses, self.copied_at = True, 0, None

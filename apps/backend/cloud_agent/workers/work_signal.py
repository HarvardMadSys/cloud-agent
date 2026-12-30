"""Wake hosts that are waiting for work as soon as there may be some.

A notification on ``agent_work_available`` names the one host that can take the
work (its group lives there, or new chats are pinned to it), or, after ``:``, a
turn any host may take. The first wakes only that host. The second is a *change*:
it wakes one waiting host, since waking every idle host for one turn costs a claim
each: the one with the most room, and among equals the one whose wait ends soonest.
A woken host whose claim finds nothing wakes the next, until a claim takes that turn
or every waiting host has tried; a host nobody wakes still claims when its own wait
times out. A host that lately left a turn to another comes after the rest, so one
that is slow, paused or without storage does not hold up every new turn.

A change that finds no host parked keeps its wake-up for the first host to come
back with a token from before it, so changes that arrive together each get a host
of their own.

After ``!`` the notification names a queued environment run. It wakes one waiting
host free to run it, and every wait's answer says which run no claim has taken.

Tokens are this process's own, so this assumes one main API process.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import secrets
import time

from cloud_agent.ports.change_wakes import ENVIRONMENT_RUN_PREFIX, WORK_CHANNEL

#: How long a woken host has to answer with a claim before the next is woken.
#: Checked lazily, whenever the signal is used.
CLAIM_ANSWER_S = 1.0

#: How long a host that was woken for a turn another host then took is woken after the rest.
PASSED_OVER_S = 60.0

#: What starts a payload that names a turn. No host name can (``HOST_NAME_PATTERN``).
TURN_PREFIX = ":"

#: The most environment runs kept announced, and changes kept open, at once. Past
#: it the oldest is forgotten and left to the hosts' own clocks.
ENVIRONMENT_RUNS = 4096
OPEN_CHANGES = 4096

#: How long a wake-up is kept for a host whose claim was in flight: that claim's
#: own timeout (the host's ``claim_payload``).
SPARE_KEPT_S = 30.0


class _Wait:
    """One parked wait: when it ends, its host's room and what it has seen, and its wake-up."""

    __slots__ = ("deadline", "room", "seen", "woken")

    def __init__(self, deadline: float, seen: int, room: float) -> None:
        self.deadline = deadline
        #: How much room its host had when it began to wait; more is better.
        self.room = room
        #: The newest change its host's last claim came after.
        self.seen = seen
        self.woken = asyncio.Event()


class WorkSignal:
    """A token per host that changes whenever work it can claim may have appeared."""

    channel = WORK_CHANNEL

    def __init__(self) -> None:
        """Start at a token no earlier process could have handed out."""
        self._instance = secrets.token_hex(6)
        #: The number of the newest change.
        self._generation = 0
        #: How much work only one host can take was announced, by host.
        self._host_generation: dict[str, int] = {}
        self._waits: dict[str, set[_Wait]] = {}
        #: Hosts woken for a change that have not answered: its generation, and when.
        self._woken: dict[str, tuple[int, float]] = {}
        #: Changes whose turn no claim has taken, oldest first: the turn of each.
        self._open: dict[int, str] = {}
        #: The hosts woken for an open change that did not take its turn.
        self._passed_on: dict[int, set[str]] = {}
        #: When another host last took a turn that this one was woken for.
        self._passed_over: dict[str, float] = {}
        #: Open changes that found no parked host, oldest first, and when they came.
        self._spares: dict[int, float] = {}
        #: One wake-up for a host whose claim was in flight while changes closed
        #: with every waiting host tried: the newest such change, and when the
        #: last closed. One claim covers every change before it.
        self._tried: tuple[int, float] | None = None
        #: Environment runs no claim has taken, oldest first, by the number of
        #: their announcement. ``None`` is whatever was queued while nothing here
        #: listened, which every host looks for once.
        self._environment_generation = 1
        self._environment_runs: dict[str | None, int] = {None: 1}
        #: Hosts that claim environment runs, and whether each is free to take one.
        self._environment_hosts: dict[str, bool] = {}

    def token_for(self, host: str) -> str:
        """The token ``host`` passes back to wait for a newer one."""
        return f"{self._instance}:{self._generation}:{self._host_generation.get(host, 0)}"

    def notified(self, payload: str) -> None:
        """Work may have appeared: an environment run, a turn, or the named host's."""
        if payload.startswith(ENVIRONMENT_RUN_PREFIX):
            self._environment_run_queued(payload.removeprefix(ENVIRONMENT_RUN_PREFIX))
        elif payload.startswith(TURN_PREFIX):
            self._turn_queued(payload.removeprefix(TURN_PREFIX))
        else:
            self._expire()
            self._host_generation[payload] = self._host_generation.get(payload, 0) + 1
            self._release(payload)

    def _turn_queued(self, turn: str) -> None:
        self._expire()
        self._generation += 1
        self._open[self._generation] = turn
        while len(self._open) > OPEN_CHANGES:
            self._close(next(iter(self._open)))
        if not self._wake(self._generation):
            self._spares[self._generation] = time.monotonic()

    def _environment_run_queued(self, run_id: str) -> None:
        self._expire()
        self._environment_generation += 1
        self._environment_runs[run_id] = self._environment_generation
        while len(self._environment_runs) > ENVIRONMENT_RUNS:
            del self._environment_runs[next(iter(self._environment_runs))]
        candidates = [
            parked
            for host, waits in self._waits.items()
            if self._environment_hosts.get(host) and host not in self._woken
            for parked in waits
            if not parked.woken.is_set()
        ]
        if candidates:
            min(candidates, key=lambda parked: parked.deadline).woken.set()

    async def wait(
        self, since: str | None, timeout_s: float, *, host: str, room: float = 0.0
    ) -> str:
        """Return ``host``'s token once its wait is woken, or after ``timeout_s``.

        ``since`` is the token the host held *before* its last claim. One from
        another process, or behind on work only this host can take, answers at
        once. One behind on changes takes the oldest wake-up kept for a host like
        it and answers at once, or parks as not having claimed since. A host that
        still owes an answer for an open change claims at once and takes none.

        Of the parked hosts, the one with the most ``room`` is woken first.
        """
        self._expire()
        current = self.token_for(host)
        seen = self._generation
        if since != current:
            behind = self._seen(since, host)
            if behind is None or self._owes(host):
                return current
            spare = self._spare_for(behind)
            if spare is not None:
                self._woken[host] = (spare, time.monotonic())
                return current
            seen = behind
        parked = _Wait(time.monotonic() + timeout_s, seen, room)
        waits = self._waits.setdefault(host, set())
        waits.add(parked)
        try:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(parked.woken.wait(), timeout_s)
        finally:
            waits.discard(parked)
            if not waits and self._waits.get(host) is waits:
                del self._waits[host]
        return self.token_for(host)

    def claim_answered(self, host: str, *, claimed: str | None) -> None:
        """A claim by ``host`` answered, with the turn it took or with nothing.

        A turn taken closes the changes that announced it, whoever took it, and
        nothing else. A woken host that took another turn still owes an answer for
        its change, by the time it already had; one that found nothing wakes the
        next.
        """
        if claimed is not None:
            for generation in [g for g, turn in self._open.items() if turn == claimed]:
                self._taken(generation, host)
        elif (woken := self._woken.pop(host, None)) is not None:
            self._pass_on(woken[0], host)
        if not self._owes(host):
            self._woken.pop(host, None)
        self._expire()

    def environment_token(self) -> str | None:
        """The newest announced environment run no claim has taken, or ``None``."""
        if not self._environment_runs:
            return None
        return f"{self._instance}:{max(self._environment_runs.values())}"

    def environment_claim_answered(self, host: str, *, claimed: str | None) -> None:
        """An environment claim by ``host`` answered, with the run it took or with nothing.

        A host that took one claims again only once its run is over, so it is not
        woken for another until a claim of its finds nothing.
        """
        self._expire()
        self._environment_hosts[host] = claimed is None
        if claimed is not None:
            self._environment_runs.pop(claimed, None)

    def reset(self, *, listening: bool) -> None:
        """A notification sent while nothing listened is gone: every host claims to find out."""
        _ = listening
        self._instance = secrets.token_hex(6)
        self._woken.clear()
        self._open.clear()
        self._passed_on.clear()
        self._spares.clear()
        self._tried = None
        for host in self._waits:
            self._release(host)
        self._environment_generation += 1
        self._environment_runs = {None: self._environment_generation}

    def _seen(self, since: str | None, host: str) -> int | None:
        """The change ``since`` names, when changes are all it is behind on."""
        instance, _, rest = (since or "").partition(":")
        generation, _, host_generation = rest.partition(":")
        if instance != self._instance or host_generation != str(self._host_generation.get(host, 0)):
            return None
        with contextlib.suppress(ValueError):
            seen = int(generation)
            if 0 <= seen < self._generation:
                return seen
        return None

    def _owes(self, host: str) -> bool:
        """Whether ``host`` was woken for a change that is still open, and has not answered."""
        woken = self._woken.get(host)
        return woken is not None and woken[0] in self._open

    def _spare_for(self, behind: int) -> int | None:
        """Take the oldest kept wake-up whose change came after ``behind``."""
        oldest = time.monotonic() - SPARE_KEPT_S
        self._spares = {g: kept_at for g, kept_at in self._spares.items() if kept_at >= oldest}
        if self._tried is not None and self._tried[1] < oldest:
            self._tried = None
        tried = self._tried if self._tried is not None and self._tried[0] > behind else None
        for generation, kept_at in self._spares.items():
            if generation > behind and (tried is None or kept_at <= tried[1]):
                del self._spares[generation]
                return generation
        if tried is None:
            return None
        self._tried = None
        return tried[0]

    def _release(self, host: str) -> None:
        for parked in self._waits.get(host, ()):
            parked.woken.set()

    def _wake(self, generation: int) -> bool:
        """Wake the host with the most room among those that have not claimed since."""
        passed_over_since = time.monotonic() - PASSED_OVER_S
        candidates = [
            (
                self._passed_over.get(host, -math.inf) > passed_over_since,
                -parked.room,
                parked.deadline,
                host,
                parked,
            )
            for host, waits in self._waits.items()
            if host not in self._woken
            for parked in waits
            if parked.seen < generation and not parked.woken.is_set()
        ]
        if not candidates:
            return False
        *_, host, parked = min(candidates, key=lambda candidate: candidate[:3])
        parked.woken.set()
        self._woken[host] = (generation, time.monotonic())
        return True

    def _close(self, generation: int) -> None:
        del self._open[generation]
        self._spares.pop(generation, None)
        self._passed_on.pop(generation, None)

    def _taken(self, generation: int, host: str) -> None:
        """Close a change whose turn ``host`` took, and note who was woken for it in vain.

        Only a turn that was taken says so: an ended turn is announced too, and no host
        finds anything for it.
        """
        now = time.monotonic()
        for other in self._passed_on.get(generation, ()):
            self._passed_over[other] = now
        self._passed_over.pop(host, None)
        self._close(generation)

    def _pass_on(self, generation: int, host: str) -> None:
        """Hand ``host``'s wake-up on, unless the change's turn has been taken.

        With every waiting host tried the change closes, leaving a wake-up for a
        host whose claim was in flight.
        """
        if generation not in self._open:
            return
        self._passed_on.setdefault(generation, set()).add(host)
        if self._wake(generation):
            return
        self._close(generation)
        now = time.monotonic()
        if self._tried is not None and self._tried[1] >= now - SPARE_KEPT_S:
            generation = max(generation, self._tried[0])
        self._tried = (generation, now)

    def _expire(self) -> None:
        """Count a woken host that has not answered in time as having found nothing."""
        now = time.monotonic()
        for host, (generation, woken_at) in list(self._woken.items()):
            if now - woken_at >= CLAIM_ANSWER_S:
                del self._woken[host]
                self._pass_on(generation, host)

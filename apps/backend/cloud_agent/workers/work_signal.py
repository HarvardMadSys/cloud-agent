"""Wake hosts that are waiting for work as soon as there may be some.

A host that finds nothing to claim parks a request on ``/v1/agent/worker/wait``
instead of sleeping. This process answers it the moment Postgres notifies
``agent_work_available``, which triggers on ``agent_jobs`` do when a job is
queued, requeued or ends (migration ``0029``), and the host claims again. The
connection that hears it is the process's shared listener (``notifications``).

A notification names the host when only that host can take the work: a
retained conversation's turn runs where its group lives (migration ``0092``),
and while an operator pins new chats to one host, a conversation with no group
yet runs there (``0129``). Then only that host is woken, and every other host
keeps waiting instead of spending a claim on work it cannot take.

An empty one, work any host may take, such as every new conversation, wakes one
waiting host rather than all of them: woken together, a thousand idle hosts
spent a thousand claims and two thousand credential reads on one turn, and
held the whole pool for a second. The one woken is the host whose own wait
ends soonest, so its claim is one it was about to make anyway. Its claim's
answer comes back here (:meth:`WorkSignal.claim_answered`). If it found
nothing, the next waiting host that has not claimed since the change is woken,
and so on until a claim takes work of that kind or every waiting host has
tried, so a host that cannot take the work does not leave it to the others'
timeouts. A woken host that has not answered within :data:`CLAIM_ANSWER_S`
counts as having found nothing. Every host that is not woken still claims when
its own wait times out, as before.

The token a host passes back is this process's own, so it assumes what the
lifespan already does: one main API process. Its reaper and maintenance loops
run once per process, and a second one would renew every grant twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import secrets
import time

CHANNEL = "agent_work_available"

#: Hosts woken at once for a change any host may take. When the woken host can
#: take the work, its claim is the only one the change costs; when it cannot,
#: its empty claim wakes the next. So this bounds the claims a change costs, not
#: how many hosts it can reach.
WAKE_HOSTS = 1

#: How long a woken host has to answer with a claim before the next host is
#: woken anyway. A host can be woken and not claim: it stopped, an environment
#: test took the slot it had, or it is refreshing its runtime qualification.
CLAIM_ANSWER_S = 1.0


class _Wait:
    """One parked wait: when it ends, what its host has seen, and its wake-up."""

    __slots__ = ("deadline", "seen", "woken")

    def __init__(self, deadline: float, seen: int) -> None:
        self.deadline = deadline
        #: The generation of host-less changes its host's last claim came after.
        self.seen = seen
        self.woken = asyncio.Event()


class WorkSignal:
    """A token per host that changes whenever work it can claim may have appeared.

    It is also the shared listener's receiver for ``agent_work_available``.
    """

    channel = CHANNEL

    def __init__(self) -> None:
        """Start at a token no earlier process could have handed out."""
        self._instance = secrets.token_hex(6)
        #: Changes any host may be able to take.
        self._generation = 0
        #: Changes only one host can take, by host. ``None`` counts every one of
        #: them, for a wait that names no host.
        self._host_generation: dict[str | None, int] = {}
        self._waits: dict[str | None, set[_Wait]] = {}
        #: Hosts woken for a change any host may take whose claim has not
        #: answered yet: the generation they were woken for, and when.
        self._woken: dict[str, tuple[int, float]] = {}
        #: Wake-ups a change found no parked host for. The next host that waits
        #: with a token from before that change claims at once instead.
        self._spare = 0
        #: The latest change a claim of work any host may take settled: the
        #: change its host was woken for, or for a host that was not woken (its
        #: own timeout's claim), every change so far.
        self._taken = 0

    def token_for(self, host: str | None) -> str:
        """The token ``host`` passes back to wait for a newer one."""
        return f"{self._instance}:{self._generation}:{self._host_generation.get(host, 0)}"

    @property
    def token(self) -> str:
        """The current token of a wait that names no host."""
        return self.token_for(None)

    def notify(self, host: str | None = None) -> None:
        """Advance the tokens a change concerns and wake the waits it is for.

        Without ``host`` the change may be any host's work: every token
        advances, and :data:`WAKE_HOSTS` waiting hosts are woken, with every
        wait that names no host. With one it is work only that host can take:
        its token and the host-less one advance, and only those waits are
        released.
        """
        self._expire()
        if host is None:
            self._generation += 1
            self._release(None)
            woken = self._wake(self._generation, WAKE_HOSTS)
            self._spare = min(WAKE_HOSTS, self._spare + WAKE_HOSTS - woken)
            return
        for key in (host, None):
            self._host_generation[key] = self._host_generation.get(key, 0) + 1
            self._release(key)

    async def wait(self, since: str | None, timeout_s: float, *, host: str | None = None) -> str:
        """Return ``host``'s token once its wait is woken, or after ``timeout_s``.

        A host passes the token it held *before* its last claim. One from an
        earlier process, none at all, or one behind on work only this host can
        take answers at once: what changed since is unknown, or is this host's
        alone, and claiming again costs one query. One behind only on work any
        host may take answers at once while that change has woken fewer hosts
        than :data:`WAKE_HOSTS`; otherwise the wait parks as one whose host has
        not claimed since the change, which the next empty claim may wake.
        """
        self._expire()
        current = self.token_for(host)
        seen = self._generation
        if since != current:
            behind = self._seen(since, host)
            if behind is None or host is None:
                return current
            if self._spare:
                self._spare -= 1
                self._woken[host] = (self._generation, time.monotonic())
                return current
            seen = behind
        parked = _Wait(time.monotonic() + timeout_s, seen)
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

    def claim_answered(self, host: str, *, claimed: bool, any_host: bool) -> None:
        """A claim by ``host`` answered, with a turn or with nothing.

        ``any_host`` says the turn was one any host could have taken, rather
        than one that had to run on this host. A host woken for such work that
        found nothing wakes the next waiting host that has not claimed since
        that change, unless a claim has taken work of that kind since. A turn
        only this host could take settles nothing: its next claim answers.
        """
        woken = self._woken.get(host)
        if claimed and any_host:
            # A woken host took what it was woken for, normally; a change after
            # that one is still another turn's. A host nobody woke may have
            # taken any of them.
            settled = self._generation if woken is None else woken[0]
            self._taken = max(self._taken, settled)
        if woken is not None:
            if claimed and not any_host:
                self._woken[host] = (woken[0], time.monotonic())
            else:
                del self._woken[host]
                if not claimed:
                    self._pass_on(woken[0])
        self._expire()

    def waiting(self, host: str | None) -> int:
        """How many waits of ``host`` are parked; for tests and diagnostics."""
        return len(self._waits.get(host, ()))

    def notified(self, payload: str) -> None:
        """Work may have appeared, for the host the payload names or for any host."""
        self.notify(payload or None)

    def reset(self, *, listening: bool) -> None:
        """A notification sent while nothing listened is gone: claim to find out.

        It may have been any host's, so every parked wait is released, and a new
        instance makes every token in flight answer its next wait at once. That
        costs every waiting host a query, where missing it costs a wait.
        """
        _ = listening
        self._instance = secrets.token_hex(6)
        self._woken.clear()
        self._spare = 0
        for key in list(self._waits):
            self._release(key)

    def _seen(self, since: str | None, host: str | None) -> int | None:
        """The host-less generation ``since`` names, when that is all it is behind on."""
        instance, _, rest = (since or "").partition(":")
        generation, _, host_generation = rest.partition(":")
        if instance != self._instance or host_generation != str(self._host_generation.get(host, 0)):
            return None
        with contextlib.suppress(ValueError):
            seen = int(generation)
            if 0 <= seen < self._generation:
                return seen
        return None

    def _release(self, key: str | None) -> None:
        """Release every wait parked under ``key``."""
        for parked in self._waits.get(key, ()):
            parked.woken.set()

    def _wake(self, generation: int, count: int) -> int:
        """Wake up to ``count`` hosts that have not claimed since ``generation``.

        The waits that end soonest go first. Returns how many hosts were woken.
        """
        candidates = [
            (host, parked)
            for host, waits in self._waits.items()
            if host is not None and host not in self._woken
            for parked in waits
            if parked.seen < generation and not parked.woken.is_set()
        ]
        now = time.monotonic()
        woken = 0
        for host, parked in heapq.nsmallest(count, candidates, key=lambda pair: pair[1].deadline):
            if host in self._woken:
                continue
            parked.woken.set()
            self._woken[host] = (generation, now)
            woken += 1
        return woken

    def _pass_on(self, generation: int) -> None:
        """Hand a woken host's wake-up on, unless the work has been taken since."""
        if self._taken >= generation:
            return
        if not self._wake(generation, 1):
            self._spare = min(WAKE_HOSTS, self._spare + 1)

    def _expire(self) -> None:
        """Count a woken host that has not answered in time as having found nothing."""
        now = time.monotonic()
        late = [
            (host, generation)
            for host, (generation, woken_at) in self._woken.items()
            if now - woken_at >= CLAIM_ANSWER_S
        ]
        for host, generation in late:
            del self._woken[host]
            self._pass_on(generation)

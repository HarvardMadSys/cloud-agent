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

Otherwise the work is a turn any host may take, such as every new
conversation's, and the notification names the turn (``:`` and its job id,
``0129``). It wakes one waiting host rather than all of them: woken together, a
thousand idle hosts spent a thousand claims and two thousand credential reads
on one turn, and held the whole pool for a second. The one woken is the host
whose own wait ends soonest, so its claim is one it was about to make anyway.

Every claim's answer comes back here with the turn it took
(:meth:`WorkSignal.claim_answered`), and a turn taken closes the change that
announced it, whoever took it. A woken host that found nothing wakes the next
waiting host that has not claimed since its change, and so on until a claim
takes that turn or every waiting host has tried, so a host that cannot take
the work does not leave it to the others' timeouts. A woken host that has not
answered within :data:`CLAIM_ANSWER_S` counts as having found nothing. That is
checked lazily, whenever the signal is next used (a notification, a wait or a
claim's answer), not on a timer of its own; with hosts waiting, waits arrive
all the time. Every host that is not woken still claims when its own wait times
out, as before.

A change that finds no host parked, every host's claim being in flight, keeps
its wake-up for the first host to come back with a token from before it. That
host chases that change, not the newest one, so two changes that arrive
together each get a host of their own: one host taking the later turn does not
leave the earlier change with nobody to pass it on. A host that still answers
for an open change claims at once when its token is behind, but takes no other
change's wake-up, which stays for the next host to come back. The turns it
takes meanwhile give it no longer to answer than :data:`CLAIM_ANSWER_S` from
when it was woken. A change that closes with every waiting host tried keeps a
wake-up too, for a host whose claim was in flight then. At most
:data:`WAKE_HOSTS` such are kept, all for the newest of those changes,
whichever closed last, since one claim covers every change before it.

The token a host passes back is this process's own, so it assumes what the
lifespan already does: one main API process. Its reaper and maintenance loops
run once per process, and a second one would renew every grant twice.

An environment run, a test or a prebuild, is announced on the same channel by
the writer that queued it, once its transaction has committed (``!`` and the
run's id, ``cloud_agent.ports.change_wakes``). Every wait's answer says which
announced run no claim has taken yet (:meth:`WorkSignal.environment_token`),
and an idle host asks for an environment run when one was announced after its
own last claim that found none, and otherwise once a minute
(``cloud_agent_host.environment_tests``), where every idle host asked every
five seconds before. The announcement also wakes one waiting host that claims
environment runs and runs none, the one whose wait ends soonest; when that host
cannot take the run, the others find it announced in their next answers. Each
environment claim's answer comes back here
(:meth:`WorkSignal.environment_claim_answered`): the run it took is announced no
more, and the host that took it is not woken for another until its next claim,
which it sends only when that run is over.
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import secrets
import time
from collections import deque

from cloud_agent.ports.change_wakes import ENVIRONMENT_RUN_PREFIX, WORK_CHANNEL

CHANNEL = WORK_CHANNEL

#: Hosts woken at once for a change any host may take. When the woken host can
#: take the work, its claim is the only one the change costs; when it cannot,
#: its empty claim wakes the next. So this bounds the claims a change costs, not
#: how many hosts it can reach.
WAKE_HOSTS = 1

#: How long a woken host has to answer with a claim before the next host is
#: woken anyway. A host can be woken and not claim: it stopped, an environment
#: test took the slot it had, or it is refreshing its runtime qualification.
#: Checked lazily (``WorkSignal._expire``).
CLAIM_ANSWER_S = 1.0

#: What starts a payload that names a turn rather than a host (``0129``). No host
#: name can start with it (``HOST_NAME_PATTERN``).
TURN_PREFIX = ":"

#: The most environment runs kept announced at once. Past this the one
#: announced longest ago is forgotten, and left to the hosts' minute.
ENVIRONMENT_RUNS = 4096

#: The most hosts known to claim environment runs. Past this the one heard
#: from longest ago is forgotten until its next environment claim.
ENVIRONMENT_HOSTS = 4096

#: The most changes kept open at once. A change is open until a claim takes its
#: turn or every waiting host has tried; past this the oldest is forgotten, and
#: its turn is left to the hosts' timeouts. Wake-ups kept for hosts whose claims
#: were in flight when an open change came are bounded the same way.
OPEN_CHANGES = 4096

#: How long a wake-up is kept for a host whose claim was in flight when its
#: change came. Such a host comes back within its claim's own timeout (30 s, in
#: the host's ``claim_payload``; a test holds the two together); one kept
#: longer has nobody left to wake.
SPARE_KEPT_S = 30.0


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
        #: Wake-ups a change found no parked host for, oldest first: the change's
        #: generation and when it was kept. The next host that waits with a
        #: token from before that change claims at once instead, for that change.
        self._spares: deque[tuple[int, float]] = deque(maxlen=OPEN_CHANGES)
        #: The same, kept when a change closed with every waiting host tried, for
        #: a host whose claim was in flight then: at most :data:`WAKE_HOSTS`, all
        #: for the newest such change and kept from the last to close.
        self._tried: deque[tuple[int, float]] = deque(maxlen=WAKE_HOSTS)
        #: Changes any host may take whose turn no claim has taken yet, oldest
        #: first: by generation, the turn each announced, or ``None`` for a
        #: notification that named none.
        self._open: dict[int, str | None] = {}
        #: Environment runs announced that no claim has taken yet, oldest
        #: first: by run id, the number of the announcement. ``None`` stands
        #: for whatever was queued while nothing here listened (a start, a
        #: listener lost), which every host looks for once.
        self._environment_generation = 1
        self._environment_runs: dict[str | None, int] = {None: 1}
        #: Hosts that claim environment runs, and whether each may take one
        #: now: not from a claim that took one until its next claim.
        self._environment_hosts: dict[str, bool] = {}

    def token_for(self, host: str | None) -> str:
        """The token ``host`` passes back to wait for a newer one."""
        return f"{self._instance}:{self._generation}:{self._host_generation.get(host, 0)}"

    @property
    def token(self) -> str:
        """The current token of a wait that names no host."""
        return self.token_for(None)

    def notify(self, host: str | None = None, *, turn: str | None = None) -> None:
        """Advance the tokens a change concerns and wake the waits it is for.

        Without ``host`` the change may be any host's work, ``turn`` when the
        notification named it: every token advances, the change stays open
        until a claim takes that turn, and :data:`WAKE_HOSTS` waiting hosts are
        woken, with every wait that names no host. With ``host`` it is work only
        that host can take: its token and the host-less one advance, and only
        those waits are released.
        """
        self._expire()
        if host is None:
            self._generation += 1
            self._open[self._generation] = turn
            while len(self._open) > OPEN_CHANGES:
                del self._open[next(iter(self._open))]
            self._release(None)
            woken = self._wake(self._generation, WAKE_HOSTS)
            kept = (self._generation, time.monotonic())
            self._spares.extend([kept] * (WAKE_HOSTS - woken))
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
        host may take answers at once if a change it may have missed kept a
        wake-up no parked host took, and the host is then woken for that
        change, the oldest such; otherwise the wait parks as one whose host has
        not claimed since the change, which the next empty claim may wake. A
        host that still owes an answer for an open change it was woken for
        answers at once too, taking no wake-up: its claim gives that answer, and
        the wake-up stays for the next host. With the current token it parks,
        and the change is passed on after :data:`CLAIM_ANSWER_S` as before.
        """
        self._expire()
        current = self.token_for(host)
        seen = self._generation
        if since != current:
            behind = self._seen(since, host)
            if behind is None or host is None or self._owes(host):
                return current
            spare = self._spare_for(behind)
            if spare is not None:
                self._woken[host] = (spare, time.monotonic())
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

    def claim_answered(self, host: str, *, claimed: str | None) -> None:
        """A claim by ``host`` answered, with the turn it took or with nothing.

        A turn taken closes every change that announced it, whoever took it: a
        host woken for that change that then finds nothing wakes no one, and no
        chain walks the waiting hosts for a turn a timeout's claim already took.
        It closes nothing else, so a turn only this host could take (a retained
        group's, or a pinned new chat's) settles no change any host may take,
        and neither does another change's turn. A woken host whose change is
        still open owes an answer for it, which its next claim gives. It keeps
        the time it was woken: the turns it takes give it no longer than
        :data:`CLAIM_ANSWER_S` from then to answer. A woken host that found
        nothing wakes the next waiting host that has not claimed since its
        change.
        """
        woken = self._woken.pop(host, None)
        if claimed is not None:
            for generation in [g for g, turn in self._open.items() if turn == claimed]:
                del self._open[generation]
        if woken is None:
            self._expire()
            return
        generation = woken[0]
        if claimed is None:
            self._pass_on(generation)
        elif generation in self._open:
            if self._open[generation] is None:
                # A notification that named no turn (one not from the trigger):
                # nothing says which turn it was, so the host it woke settles it
                # by taking any turn, as every success did before turns were named.
                del self._open[generation]
            else:
                self._woken[host] = woken
        self._expire()

    def environment_token(self) -> str | None:
        """What a wait's answer says about environment runs.

        ``None`` when no run announced waits for a claim. Otherwise this
        process and the number of the newest announcement no claim has taken:
        a host whose last environment claim that found nothing was sent with
        that number or a later one has looked for it already.
        """
        if not self._environment_runs:
            return None
        return f"{self._instance}:{max(self._environment_runs.values())}"

    def environment_notified(self, run_id: str | None) -> None:
        """An environment run was queued: announce it, and wake one host that may take it.

        The host woken is the one whose wait ends soonest among those that
        claim environment runs and run none. Its wait's answer carries the
        announcement, and so does every other host's next one.
        """
        self._expire()
        self._environment_generation += 1
        self._environment_runs.pop(run_id, None)
        self._environment_runs[run_id] = self._environment_generation
        while len(self._environment_runs) > ENVIRONMENT_RUNS:
            del self._environment_runs[next(iter(self._environment_runs))]
        candidates = [
            parked
            for host, waits in self._waits.items()
            if host is not None and self._environment_hosts.get(host) and host not in self._woken
            for parked in waits
            if not parked.woken.is_set()
        ]
        if candidates:
            min(candidates, key=lambda parked: parked.deadline).woken.set()

    def environment_claim_answered(self, host: str, *, claimed: str | None) -> None:
        """An environment claim by ``host`` answered, with the run it took or with nothing.

        The run taken is announced no more. A host that took one is not woken
        for the next until a claim of its finds nothing: it claims again only
        once its run is over.
        """
        self._expire()
        self._environment_hosts.pop(host, None)
        self._environment_hosts[host] = claimed is None
        while len(self._environment_hosts) > ENVIRONMENT_HOSTS:
            del self._environment_hosts[next(iter(self._environment_hosts))]
        if claimed is not None:
            self._environment_runs.pop(claimed, None)

    def notified(self, payload: str) -> None:
        """Work may have appeared: for the host the payload names, or the turn any host may take.

        Or an environment run was queued (``!`` and its id).
        """
        if payload.startswith(ENVIRONMENT_RUN_PREFIX):
            self.environment_notified(payload.removeprefix(ENVIRONMENT_RUN_PREFIX) or None)
        elif payload.startswith(TURN_PREFIX):
            self.notify(turn=payload.removeprefix(TURN_PREFIX) or None)
        else:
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
        self._open.clear()
        self._spares.clear()
        self._tried.clear()
        for key in list(self._waits):
            self._release(key)
        # An environment run queued meanwhile went unannounced too: every host
        # looks once.
        self._environment_generation += 1
        self._environment_runs = {None: self._environment_generation}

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

    def _owes(self, host: str) -> bool:
        """Whether ``host`` was woken for a change that is still open, and has not answered."""
        woken = self._woken.get(host)
        return woken is not None and woken[0] in self._open

    def _spare_for(self, behind: int) -> int | None:
        """Take the oldest kept wake-up a host whose token names ``behind`` may use.

        Its change came after ``behind``, so the host's last claim may have
        missed it. Dropped on the way: those older than :data:`SPARE_KEPT_S`,
        from the left, as each deque is kept in time order, and in one pass
        those whose change has closed since, its turn taken, which nobody needs.
        One kept after every waiting host had tried is used though its change
        has closed: it is for a host whose claim was in flight then.
        """
        oldest = time.monotonic() - SPARE_KEPT_S
        for kept in (self._spares, self._tried):
            while kept and kept[0][1] < oldest:
                kept.popleft()
        tried = next((spare for spare in self._tried if spare[0] > behind), None)
        taken: int | None = None
        spares: deque[tuple[int, float]] = deque(maxlen=OPEN_CHANGES)
        for generation, kept_at in self._spares:
            if generation not in self._open:
                continue
            if taken is None and generation > behind and (tried is None or kept_at <= tried[1]):
                taken = generation
            else:
                spares.append((generation, kept_at))
        self._spares = spares
        if taken is None and tried is not None:
            self._tried.remove(tried)
            taken = tried[0]
        return taken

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
        """Hand a woken host's wake-up on, unless the change's turn has been taken.

        With no waiting host left that has not claimed since, the change closes:
        its turn is left to the hosts' timeouts, and to a spare wake-up for a
        host whose claim was in flight. At most :data:`WAKE_HOSTS` such are
        kept. Changes close in any order, and that host's claim covers every
        change before it, so each is for the newest change closed within
        :data:`SPARE_KEPT_S`, kept from the last close.
        """
        if generation not in self._open:
            return
        if not self._wake(generation, 1):
            del self._open[generation]
            now = time.monotonic()
            kept = [spare for spare in self._tried if spare[1] >= now - SPARE_KEPT_S]
            newest = max([generation, *(spare[0] for spare in kept)])
            self._tried = deque([(newest, now)] * (len(kept) + 1), maxlen=WAKE_HOSTS)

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

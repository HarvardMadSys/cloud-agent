"""Observe what goes wrong in retained sandboxes, and hold it until it is stored.

Three sources, one outbox ("Sandbox incidents" in ``docs/developer/operations.md``):

- **Docker events**: a container's ``oom`` and ``die``. A ``die`` preceded by Docker's
  ``kill`` was asked for, and is not an incident.
- **Resource readings** near a limit, and archives that were not built for lack of room.
- **In-sandbox journals**: the browser service and each slot's MCP runner append failures
  to a bounded JSONL journal, read in one exec per sandbox from the last cursor held.

The first observation of a kind for a subject is a row at once, repeats within the window
one ``.repeated`` row, and rows past a sandbox's hourly cap one ``dropped`` row. An
observation is counted once, by the id of its source, since Docker replays events after a
reconnect. The outbox holds rows until a heartbeat answer confirms them; the control
plane's unique index makes a resend a no-op.

A slot is reused, so a member-scoped row is attributed by the credential digest the runner
journaled (:data:`MEMBER_CREDENTIALS`), never by who holds the slot. A failure whose
credential the host never admitted to that slot is not recorded.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import socket
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import httpx

from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.observe.resources import daemon_client
from cloud_agent_shared.sandbox_incidents import (
    DROPPED_KIND,
    MCP_PHASES,
    MEMBER_KINDS,
    REPEATED_SUFFIX,
    SandboxIncident,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from cloud_agent_host.observe.sandbox_resources import DockerResourceReading
    from cloud_agent_shared.sandbox_incidents import UnarchivedKind

logger = get_logger(__name__)

#: Repeats of a kind for one subject within this long become one summary row.
WINDOW_S = 60.0
#: How far a journal line's own time may be from the host's and still be used.
JOURNAL_CLOCK_SLACK_S = 86400.0
#: Rows one sandbox may send an hour, summaries included; the rest are counted.
HOURLY_CAP = 60
#: Rows one sandbox's outbox holds unconfirmed; the oldest go first, counted.
OUTBOX_MAX = 64
#: How often a running sandbox's journals are read.
DRAIN_INTERVAL_S = 60.0
#: A reading at this share of its limit is ``*_high``; it re-arms below the second.
HIGH_SHARE = 0.9
REARM_SHARE = 0.8
#: A ``die`` within this long of Docker's ``kill`` for the same container was asked for.
KILL_GRACE_S = 120.0
MAX_TARGETS = 4096
#: Source ids remembered so a replay is not counted again.
MAX_SEEN = 8192
MAX_MEMBER_CREDENTIALS = 4096
_HOLDS_SLOT = frozenset({"starting", "live", "restarting"})

#: What an incident's id can hold as it is; the colon parts an id.
_JOURNAL_NAME = re.compile(r"[!-9;-~]{1,16}")
BROWSER_JOURNAL = "/run/agent-browser/events.jsonl"
MCP_SLOTS = "/run/agent-mcp-slots"
#: The most one drain prints back.
MAX_DRAIN_BYTES = 512 * 1024
#: Journal names remembered for each file; an honest file has one.
MAX_JOURNAL_NAMES = 64
#: A drain's stdout: its lines, and the paths they are listed under.
DRAIN_REPLY_MAX_BYTES = MAX_DRAIN_BYTES + 64 * 1024

#: Run as root in the ``agent`` group: prints each journal's lines newer than its cursor.
#:
#: Whoever writes one journal must not silence the others, so each has an equal share of
#: what is left of the budget and of the bytes read. A line is charged what it takes once
#: printed, since JSON escapes a character to as many as twelve bytes. One over the line
#: limit is passed over; one that did not fit is read by the next drain. A file larger than
#: its share is read from its end.
#:
#: Only a line the host can take a cursor from is printed, so each drain moves on.
#: ``known`` gives the highest seq read of each journal name; a file of more names than the
#: host remembers has only its cursor.
DRAIN_SCRIPT = r"""
import json, os, stat, sys
request = json.loads(sys.stdin.read())
journals, known, budget = request["journals"], request["known"], request["budget"]
scan = 16 * 1024 * 1024
line_max = min(8192, budget // max(1, len(journals)))


def lines_of(handle, window):
    # Every whole line of at most line_max bytes in the file's last window bytes.
    start = max(0, os.fstat(handle.fileno()).st_size - window)
    # From one byte before, so that a line starting at the window is not cut.
    handle.seek(max(0, start - 1))
    left, passing = window + 1, start > 0
    while left > 0:
        raw = handle.readline(min(line_max + 1, left))
        if not raw:
            return
        left -= len(raw)
        ended = raw.endswith(b"\n")
        if passing or (not ended and len(raw) > line_max):
            passing = not ended
            continue
        if len(raw) < 20:
            # Too short to name a journal and a seq.
            continue
        yield raw.decode("utf-8", "replace").rstrip("\r\n")


def place(line):
    # The journal and seq the host would take from the line, or None.
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(entry, dict):
        return None
    journal, seq = entry.get("journal"), entry.get("seq")
    if not isinstance(journal, str) or not 0 < len(journal) <= 64:
        return None
    if type(seq) is not int or not 0 <= seq < 2**63:
        return None
    return journal, seq


def newer(handle, cursor, names, share, window):
    fresh, used, full = [], 0, False
    for line in lines_of(handle, window):
        at = place(line)
        if at is None:
            continue
        if names is None and at == cursor:
            # Everything up to here was read by an earlier drain.
            fresh, used, full = [], 0, False
            continue
        cost = len(json.dumps(line)) + 2
        last = names.get(at[0], -1) if names is not None else cursor[1]
        if at[1] <= last and (names is not None or at[0] == cursor[0]):
            continue
        if full or cost > line_max:
            continue
        if used + cost > share:
            full = True
            continue
        used += cost
        fresh.append(line)
    return fresh, used


out = {}
for done, (path, cursor) in enumerate(journals.items()):
    left = len(journals) - done
    window = scan // left
    try:
        # Never waits for a FIFO's writer, nor follows a link out of the directory.
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                continue
            cursor = tuple(cursor)
            out[path], used = newer(handle, cursor, known.get(path), budget // left, window)
    except OSError:
        continue
    budget -= used
    scan -= min(window, info.st_size)
print(json.dumps(out))
"""


def slot_journal(slot: int) -> str:
    """The incident journal of one slot's MCP runner."""
    return f"{MCP_SLOTS}/{slot}/events.jsonl"


@dataclass
class _Target:
    sandbox_id: str
    container_id: str
    running: bool
    #: The member holding each resident slot now.
    slots: dict[int, str] = field(default_factory=dict)


@dataclass
class _Window:
    first_id: str
    kind: str
    scope: Literal["sandbox", "member"]
    thread_id: str | None
    started: float
    ended: float
    #: When the host saw it. ``started`` can be a time a sandbox program wrote.
    opened: float
    details: dict[str, Any]
    repeats: int = 0


class MemberCredentials:
    """Whose credential each admitted digest is, per sandbox; bounded. Thread-safe.

    A digest is one residency's, so an old failure keeps its owner however its slot was reused.
    """

    def __init__(self, limit: int = MAX_MEMBER_CREDENTIALS) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self._members: OrderedDict[tuple[str, str], tuple[str, int]] = OrderedDict()

    def admitted(self, sandbox_id: str, digest: str, *, thread_id: str, slot: int) -> None:
        """Remember that ``digest`` is ``thread_id``'s, admitted to ``slot``."""
        with self._lock:
            self._members[(sandbox_id, digest)] = (thread_id, slot)
            self._members.move_to_end((sandbox_id, digest))
            while len(self._members) > self._limit:
                self._members.popitem(last=False)

    def thread(self, sandbox_id: str, digest: str, *, slot: int | None = None) -> str | None:
        """The chat whose credential ``digest`` is, in that sandbox; ``None`` if unknown.

        With ``slot``, also ``None`` unless it was admitted there.
        """
        with self._lock:
            found = self._members.get((sandbox_id, digest))
        return None if found is None or slot not in (None, found[1]) else found[0]

    def slots(self, sandbox_id: str) -> set[int]:
        """Every slot a member of the sandbox was admitted to."""
        with self._lock:
            return {
                slot for (sandbox, _), (_, slot) in self._members.items() if sandbox == sandbox_id
            }


MEMBER_CREDENTIALS = MemberCredentials()


class IncidentOutbox:
    """Final rows per sandbox, from observations; held until confirmed. Thread-safe."""

    def __init__(self, *, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        #: The observations already counted, by their source's id.
        self._seen: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._rows: dict[str, deque[SandboxIncident]] = {}
        self._windows: dict[tuple[str, str, str, str], _Window] = {}
        #: Rows sent per (sandbox, hour), and rows dropped there.
        self._sent: dict[tuple[str, int], int] = {}
        self._dropped: dict[tuple[str, int], int] = {}

    def observe(
        self,
        sandbox_id: str,
        kind: str,
        *,
        incident_id: str,
        observed_at: float,
        thread_id: str | None = None,
        subject: str = "",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """One observation: a row now, or a repeat counted into its window."""
        scope: Literal["sandbox", "member"] = "member" if kind in MEMBER_KINDS else "sandbox"
        if scope == "member" and thread_id is None:
            return  # nobody to tell: the slot's member is gone
        key = (sandbox_id, kind, thread_id or "", subject)
        with self._lock:
            # Even after its row was confirmed and forgotten.
            if (sandbox_id, incident_id) in self._seen:
                return
            self._seen[(sandbox_id, incident_id)] = None
            while len(self._seen) > MAX_SEEN:
                self._seen.popitem(last=False)
            window = self._windows.get(key)
            if window is not None and observed_at - window.started < WINDOW_S:
                window.repeats += 1
                window.ended = max(window.ended, observed_at)
                return
            if window is not None:
                del self._windows[key]
                self._close_locked(sandbox_id, window)
            detail = dict(details or {})
            sent = self._emit_locked(
                sandbox_id,
                SandboxIncident(
                    incident_id=incident_id,
                    kind=kind,
                    scope=scope,
                    thread_id=thread_id if scope == "member" else None,
                    observed_at=float(observed_at),
                    count=1,
                    details=detail,
                ),
            )
            # A dropped row has no window, so the hourly cap also bounds how many are open.
            if sent:
                self._windows[key] = _Window(
                    incident_id,
                    kind,
                    scope,
                    thread_id,
                    observed_at,
                    observed_at,
                    self._clock(),
                    detail,
                )

    def tick(self) -> None:
        """Close windows past their minute, and hours past their end."""
        now = self._clock()
        with self._lock:
            for window_key, window in list(self._windows.items()):
                if now - window.opened >= WINDOW_S:
                    del self._windows[window_key]
                    self._close_locked(window_key[0], window)
            hour = int(now // 3600)
            for sandbox_id, bucket in [key for key in self._dropped if key[1] < hour]:
                count = self._dropped.pop((sandbox_id, bucket))
                self._queue_locked(
                    sandbox_id,
                    SandboxIncident(
                        incident_id=f"dropped:{bucket}",
                        kind=DROPPED_KIND,
                        scope="sandbox",
                        thread_id=None,
                        observed_at=float(bucket * 3600),
                        count=count,
                    ),
                )
            for key in [key for key in self._sent if key[1] < hour - 1]:
                del self._sent[key]

    def pending(self, sandbox_id: str) -> list[dict[str, Any]]:
        """The rows a beat carries for one sandbox."""
        with self._lock:
            return [row.wire() for row in self._rows.get(sandbox_id, ())]

    def confirm(self, sandbox_id: str, incident_ids: Sequence[str]) -> None:
        """Forget rows the control plane stored."""
        stored = set(incident_ids)
        with self._lock:
            rows = self._rows.get(sandbox_id)
            if rows is None:
                return
            kept = deque(row for row in rows if row.incident_id not in stored)
            if kept:
                self._rows[sandbox_id] = kept
            else:
                del self._rows[sandbox_id]

    def forget(self, sandbox_ids: set[str]) -> None:
        """Drop everything of sandboxes no longer listed: no beat would carry it."""
        with self._lock:
            for sandbox_id in list(self._rows):
                if sandbox_id not in sandbox_ids:
                    del self._rows[sandbox_id]
            for key in [key for key in self._windows if key[0] not in sandbox_ids]:
                del self._windows[key]
            for seen in [seen for seen in self._seen if seen[0] not in sandbox_ids]:
                del self._seen[seen]

    def _close_locked(self, sandbox_id: str, window: _Window) -> None:
        if not window.repeats:
            return
        self._emit_locked(
            sandbox_id,
            SandboxIncident(
                incident_id=f"{window.first_id}:repeated",
                kind=window.kind + REPEATED_SUFFIX,
                scope=window.scope,
                thread_id=window.thread_id if window.scope == "member" else None,
                observed_at=float(window.started),
                count=window.repeats,
                details={**window.details, "window_end": float(window.ended)},
            ),
        )

    def _emit_locked(self, sandbox_id: str, row: SandboxIncident) -> bool:
        """Send a row within the sandbox's hourly cap, or count it as dropped and return False.

        The hour is the host's: a row's own time can be one a sandbox program wrote.
        """
        bucket = (sandbox_id, int(self._clock() // 3600))
        if self._sent.get(bucket, 0) >= HOURLY_CAP:
            self._dropped[bucket] = self._dropped.get(bucket, 0) + 1
            return False
        self._sent[bucket] = self._sent.get(bucket, 0) + 1
        self._queue_locked(sandbox_id, row)
        return True

    def _queue_locked(self, sandbox_id: str, row: SandboxIncident) -> None:
        rows = self._rows.setdefault(sandbox_id, deque())
        if any(item.incident_id == row.incident_id for item in rows):
            return
        if len(rows) >= OUTBOX_MAX:
            oldest = rows.popleft()
            bucket = (sandbox_id, int(self._clock() // 3600))
            self._dropped[bucket] = self._dropped.get(bucket, 0) + max(1, oldest.count)
        rows.append(row)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _socket_of(response: httpx.Response) -> socket.socket | None:
    """The socket a streamed response is read from; None for a transport without one."""
    stream = response.extensions.get("network_stream")
    return stream.get_extra_info("socket") if stream is not None else None


class SandboxIncidents:
    """The host's incident observer for one sandbox manager."""

    def __init__(
        self,
        *,
        read_journals: Callable[[str, bytes], bytes | None],
        clock: Callable[[], float] = time.time,
        client_factory: Callable[[], httpx.Client] | None = None,
        members: MemberCredentials = MEMBER_CREDENTIALS,
    ) -> None:
        self.outbox = IncidentOutbox(clock=clock)
        self._read_journals = read_journals
        self._members = members
        self._clock = clock
        self._client_factory = client_factory or (lambda: daemon_client(timeout_s=10.0))
        self._lock = threading.Lock()
        self._targets: dict[str, _Target] = {}
        self._by_container: dict[str, str] = {}
        self._cursors: dict[tuple[str, str], tuple[str, int]] = {}
        #: The highest seq read of each journal name in a file; None past the limit.
        self._names: dict[tuple[str, str], dict[str, int] | None] = {}
        self._killed: dict[str, float] = {}
        self._high: set[tuple[str, str]] = set()
        self._wanted: set[str] = set()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._threads: list[threading.Thread] = []
        #: The sockets Docker subscriptions are reading, for ``close`` to end.
        self._events_sockets: set[socket.socket] = set()

    def start(self) -> None:
        """Start the Docker subscription and the journal reader."""
        if self._threads:
            return
        self._stop.clear()
        for name, target in (("events", self._watch_events), ("journals", self._drain_loop)):
            thread = threading.Thread(target=target, daemon=True, name=f"sandbox-incidents-{name}")
            thread.start()
            self._threads.append(thread)

    def close(self) -> None:
        """Stop both threads.

        A quiet daemon sends nothing, so shutting its sockets down is what wakes the
        subscription's read; closing them from here would not.
        """
        self._stop.set()
        self._wake.set()
        with self._lock:
            for events_socket in self._events_sockets:
                with contextlib.suppress(OSError):
                    events_socket.shutdown(socket.SHUT_RDWR)
            self._events_sockets.clear()
        for thread in self._threads:
            thread.join(timeout=2.0)
        self._threads = []

    def sync(
        self, rows: Sequence[Mapping[str, Any]], slots: Mapping[str, Mapping[int, str]]
    ) -> None:
        """The groups the sandbox manager holds now, and which member holds which slot."""
        targets: dict[str, _Target] = {}
        for row in rows[:MAX_TARGETS]:
            sandbox_id, container_id = row.get("sandbox_id"), row.get("container_id")
            if not isinstance(sandbox_id, str) or not isinstance(container_id, str):
                continue
            targets[sandbox_id] = _Target(
                sandbox_id,
                container_id,
                row.get("running") is True,
                dict(slots.get(sandbox_id, {})),
            )
        with self._lock:
            self._targets = targets
            self._by_container = {target.container_id: key for key, target in targets.items()}
            self._cursors = {
                key: value for key, value in self._cursors.items() if key[0] in targets
            }
            self._names = {key: value for key, value in self._names.items() if key[0] in targets}
        self.outbox.forget(set(targets))
        self.outbox.tick()

    def annotate(
        self,
        rows: Sequence[dict[str, Any]],
        groups: Mapping[str, Sequence[Mapping[str, Any]]],
        *,
        complete: bool,
    ) -> None:
        """Give each listed group its pending rows; a complete listing also syncs."""
        if complete:
            slots = {
                sandbox_id: {
                    int(member["resident_slot_id"]): str(member["thread_id"])
                    for member in members
                    if member.get("resident_state") in _HOLDS_SLOT
                    and isinstance(member.get("resident_slot_id"), int)
                }
                for sandbox_id, members in groups.items()
            }
            self.sync(rows, slots)
        for row in rows:
            row["incidents"] = self.outbox.pending(str(row.get("sandbox_id")))

    def confirm(self, confirmed: Mapping[str, Sequence[str]]) -> None:
        """Forget rows the control plane stored, by sandbox."""
        for sandbox_id, incident_ids in confirmed.items():
            self.outbox.confirm(sandbox_id, incident_ids)

    def observe_reading(self, container_id: str, reading: DockerResourceReading) -> None:
        """A reading near a limit is an incident once, until it falls back."""
        with self._lock:
            sandbox_id = self._by_container.get(container_id)
        if sandbox_id is None:
            return
        now = self._clock()
        for kind, value, limit in (
            ("memory_high", reading.mem_bytes, reading.memory_limit_bytes),
            ("pids_high", reading.pids, reading.pids_limit),
        ):
            if value is None or not limit:
                continue
            key = (container_id, kind)
            share = value / limit
            with self._lock:
                armed = key not in self._high
                if share >= HIGH_SHARE and armed:
                    self._high.add(key)
                elif share < REARM_SHARE:
                    self._high.discard(key)
                    continue
                else:
                    continue
            self.outbox.observe(
                sandbox_id,
                kind,
                incident_id=f"peak:{container_id[:12]}:{kind}:{int(now)}",
                observed_at=now,
                details={"peak": int(value), "limit": int(limit)},
            )

    def observe_unarchived(
        self, kind: UnarchivedKind, sandbox_id: str, container_id: str, limit: int | None
    ) -> None:
        """A workspace was not archived: ``limit`` is the bytes allowed, or the disk's room.

        ``None`` when neither was the reason.
        """
        now = self._clock()
        self.outbox.observe(
            sandbox_id,
            kind,
            incident_id=f"{kind}:{container_id[:12]}:{int(now)}",
            observed_at=now,
            details={} if limit is None else {"limit": limit},
        )

    def _watch_events(self) -> None:
        since = self._clock()
        backoff = 1.0
        while not self._stop.is_set():
            try:
                with self._client_factory() as client:
                    filters = json.dumps({"type": ["container"], "event": ["oom", "die", "kill"]})
                    with client.stream(
                        "GET",
                        "/events",
                        params={"since": f"{since:.0f}", "filters": filters},
                        timeout=httpx.Timeout(10.0, read=None),
                    ) as response:
                        response.raise_for_status()
                        events_socket = _socket_of(response)
                        if not self._hold(events_socket):
                            return
                        backoff = 1.0
                        try:
                            for line in response.iter_lines():
                                if self._stop.is_set():
                                    return
                                event = _json(line)
                                if event is not None:
                                    since = max(since, self.handle_event(event))
                        finally:
                            self._let_go(events_socket)
            except (httpx.HTTPError, OSError) as exc:
                if self._stop.is_set():
                    return
                logger.warning(
                    "docker event stream lost; reconnecting",
                    extra={"event": "sandbox_incidents_events_lost", "error": type(exc).__name__},
                )
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 30.0)

    def _hold(self, events_socket: socket.socket | None) -> bool:
        """Hold a subscription's socket for ``close``; False once closing has begun."""
        with self._lock:
            if self._stop.is_set():
                return False
            if events_socket is not None:
                self._events_sockets.add(events_socket)
        return True

    def _let_go(self, events_socket: socket.socket | None) -> None:
        """Release this subscription's own socket, before the stream closes it."""
        if events_socket is not None:
            with self._lock:
                self._events_sockets.discard(events_socket)

    def handle_event(self, event: Mapping[str, Any]) -> float:
        """Take one Docker event; the time it carried, for a reconnect's ``since``."""
        nanos = _int(event.get("timeNano"))
        at = nanos / 1e9 if nanos else float(_int(event.get("time")) or self._clock())
        raw_actor = event.get("Actor")
        actor: Mapping[str, Any] = raw_actor if isinstance(raw_actor, dict) else {}
        container_id = str(event.get("id") or actor.get("ID") or "")
        action = str(event.get("Action") or event.get("status") or "")
        with self._lock:
            sandbox_id = self._by_container.get(container_id)
            if action == "kill":
                self._killed[container_id] = at
                for key in [key for key, when in self._killed.items() if at - when > KILL_GRACE_S]:
                    self._killed.pop(key, None)
                return at
            asked = at - self._killed.get(container_id, float("-inf")) <= KILL_GRACE_S
        if sandbox_id is None:
            return at
        incident_id = f"docker:{container_id[:12]}:{nanos or int(at)}:{action}"
        if action == "oom":
            self.outbox.observe(
                sandbox_id, "out_of_memory", incident_id=incident_id, observed_at=at
            )
        elif action == "die" and not asked:
            raw_attributes = actor.get("Attributes")
            attributes = raw_attributes if isinstance(raw_attributes, dict) else {}
            code = str(attributes.get("exitCode", ""))
            self.outbox.observe(
                sandbox_id,
                "container_exited",
                incident_id=incident_id,
                observed_at=at,
                details={"exit_code": int(code) if code.isdigit() else None},
            )
        else:
            return at
        self.drain_soon(sandbox_id)
        return at

    def drain_soon(self, sandbox_id: str) -> None:
        """Read one sandbox's journals at the reader's next turn."""
        with self._lock:
            self._wanted.add(sandbox_id)
        self._wake.set()

    def _drain_loop(self) -> None:
        last = 0.0
        while not self._stop.is_set():
            self._wake.wait(timeout=max(1.0, DRAIN_INTERVAL_S / 6))
            self._wake.clear()
            now = time.monotonic()
            with self._lock:
                due = now - last >= DRAIN_INTERVAL_S
                wanted, self._wanted = self._wanted, set()
                running = [key for key, target in self._targets.items() if target.running]
            for sandbox_id in running if due else sorted(wanted):
                if self._stop.is_set():
                    return
                with contextlib.suppress(Exception):
                    self.drain(sandbox_id)
            if due:
                last = now
            self.outbox.tick()

    def drain(self, sandbox_id: str) -> int:
        """Read one sandbox's journals from their cursors; how many lines were new."""
        with self._lock:
            target = self._targets.get(sandbox_id)
            if target is None or not target.running:
                return 0
            # A member that stopped may have left a failure behind in its slot.
            slots = set(target.slots) | self._members.slots(sandbox_id)
            paths = [BROWSER_JOURNAL, *(slot_journal(slot) for slot in sorted(slots))]
            cursors = {path: list(self._cursors.get((sandbox_id, path), ("", 0))) for path in paths}
            known = {
                path: dict(names)
                for path in paths
                if (names := self._names.get((sandbox_id, path), {})) is not None
            }
        request = json.dumps(
            {"journals": cursors, "known": known, "budget": MAX_DRAIN_BYTES}
        ).encode()
        raw = self._read_journals(sandbox_id, request)
        document = _json(raw)
        if document is None:
            return 0
        new = refused = 0
        for path, lines in document.items():
            if path not in cursors or not isinstance(lines, list):
                continue
            for line in lines:
                entry = _json(line) if isinstance(line, str) else None
                if entry is None:
                    continue
                at = _place(entry)
                if at is None or not self._advance((sandbox_id, path), *at):
                    continue
                journal, seq = at
                new += 1
                try:
                    self._journal_entry(target, path, journal, seq, entry)
                except (ArithmeticError, TypeError, ValueError):
                    # A line that makes no row costs only itself.
                    refused += 1
        if refused:
            logger.warning(
                "sandbox journal lines refused",
                extra={"event": "sandbox_incidents_lines_refused", "count": refused},
            )
        return new

    def _advance(self, key: tuple[str, str], journal: str, seq: int) -> bool:
        """Move one file's cursor to a line; False for one already read."""
        with self._lock:
            names = self._names.setdefault(key, {})
            if names is not None:
                if seq <= names.get(journal, -1):
                    return False
                names[journal] = seq
                if len(names) > MAX_JOURNAL_NAMES:
                    self._names[key] = None
            else:
                held = self._cursors.get(key, ("", 0))
                if held[0] == journal and seq <= held[1]:
                    return False
            self._cursors[key] = (journal, seq)
            return True

    def _journal_entry(
        self, target: _Target, path: str, journal: str, seq: int, entry: Mapping[str, Any]
    ) -> None:
        kind = entry.get("kind")
        at = entry.get("ts")
        now = self._clock()
        # A sandbox program wrote the time. One far ahead would hold its window open for
        # good and be a row the control plane cannot store, holding back the whole beat.
        observed_at = now
        if (
            isinstance(at, (int, float))
            and not isinstance(at, bool)
            # Compared, not subtracted: an integer can be too large for a float.
            and now - JOURNAL_CLOCK_SLACK_S <= at <= now + JOURNAL_CLOCK_SLACK_S
        ):
            observed_at = float(at)
        incident_id = _journal_incident_id(target.container_id, path, journal, seq)
        signal = _exit_number(entry.get("signal"))
        exit_code = _exit_number(entry.get("exit_code"))
        if path == BROWSER_JOURNAL and kind == "browser_crashed":
            self.outbox.observe(
                target.sandbox_id,
                "browser_crashed",
                incident_id=incident_id,
                observed_at=observed_at,
                details={"exit_code": exit_code, "signal": signal},
            )
            return
        if kind != "mcp_server_failed" or path == BROWSER_JOURNAL:
            return
        alias = entry.get("alias")
        phase = entry.get("phase")
        member = entry.get("member")
        slot = _slot_of(path)
        if slot is None or not isinstance(alias, str) or phase not in MCP_PHASES:
            return
        thread_id = self._members.thread(target.sandbox_id, member, slot=slot) if member else None
        self.outbox.observe(
            target.sandbox_id,
            "mcp_server_failed",
            incident_id=incident_id,
            observed_at=observed_at,
            thread_id=thread_id,
            subject=f"{alias[:40]}:{phase}",
            details={"alias": alias[:40], "phase": phase, "exit_code": exit_code, "signal": signal},
        )


def _place(entry: Mapping[str, Any]) -> tuple[str, int] | None:
    """The journal and seq of a line, by the same rule as :data:`DRAIN_SCRIPT`'s."""
    journal, seq = entry.get("journal"), _int(entry.get("seq"))
    if not isinstance(journal, str) or not 0 < len(journal) <= 64:
        return None
    return (journal, seq) if seq is not None and 0 <= seq < 2**63 else None


def _exit_number(value: Any) -> int | None:
    """An exit code or signal; None for a number no process ends with."""
    number = _int(value)
    return number if number is not None and abs(number) < 2**32 else None


def _journal_incident_id(container_id: str, path: str, journal: str, seq: int) -> str:
    """One journal line's id, the same each time the line is read, by any manager.

    A slot's id names the slot, or a server that copied another journal's name and numbers
    would hide the other's events. A name no writer makes is hashed, colon included.
    """
    slot = _slot_of(path)
    if not _JOURNAL_NAME.fullmatch(journal):
        journal = "sha256-" + hashlib.sha256(json.dumps(journal).encode()).hexdigest()[:32]
    line = f"{journal}:{seq}" if slot is None else f"slot{slot}:{journal}:{seq}"
    return f"journal:{container_id[:12]}:{line}"


def _slot_of(path: str) -> int | None:
    middle = path.removeprefix(f"{MCP_SLOTS}/").removesuffix("/events.jsonl")
    return int(middle) if middle.isdigit() else None


def _json(raw: str | bytes | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = load_guest_json(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None

"""What the two loopback services beside a member's CLI have in common.

:mod:`cloud_agent_host.loopback.protocol_translator` and
:mod:`cloud_agent_host.loopback.model_passthrough` both serve a CLI's model requests on
``127.0.0.1``: how a body is sent and an answer read, when a closed connection cancels a request,
what Codex is told of a 429, and how a request's record is written.

Like them it runs in the sandbox, from the zipapp ``compat_helper`` builds, so it imports only the
standard library and ``cloud_agent_shared``.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import math
import os
import queue
import select
import socket
import ssl
import threading
import time
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.request_prefix import RECORD_VERSION, measure, record_line

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

CONNECT_TIMEOUT_S = 30.0
#: A request's body is sent in pieces of this size, each with the connection's timeout, so
#: that a slow link has time for a large one and an upstream that stops reading is given up.
SEND_PIECE_BYTES = 64 * 1024
#: How long an answer may take that the upstream gave before it stopped taking the request:
#: it has arrived by then, if there is one.
EARLY_ANSWER_TIMEOUT_S = 1.0
#: Silence allowed mid-answer (a long thinking pause).
IDLE_TIMEOUT_S = 900.0
#: How long Codex is told to wait in all, from the first 429 on. It waits without a word,
#: tries five more times, and fails a 429 without ``Retry-After`` at once. Claude Code tells
#: the chat of each wait and takes no more than 60 seconds for one.
MAX_CODEX_WAIT_S = 60.0
#: The shortest wait before each of those tries, also where the provider names none.
CODEX_WAITS_S = (1, 4, 9, 15, 20)
#: The requests this is known of at once, the oldest dropped first.
MAX_CODEX_WAITS = 64
#: Codex tries again at once when its wait is over. A 429 this long after the last allowed
#: one is a new matter, though the request may read the same.
CODEX_RETRY_GRACE_S = 15.0


class LaunchError(Exception):
    """The trusted launch is missing or malformed; nothing is started."""


#: Prefixes one meter remembers before it starts over (and repeats a record).
MAX_REMEMBERED_PREFIXES = 256


class PrefixMeter:
    """Measure each request; a whole record for a prefix seen first, a repeat after.

    Thread-safe.
    """

    def __init__(self, *, mode: str) -> None:
        self.mode = mode
        self._seen: set[str] = set()
        self._lock = threading.Lock()

    def report(self, protocol: str, body: Any, emit: Callable[[bytes], bool]) -> None:
        """Measure ``body`` and ``emit`` its line.

        A line ``emit`` drops leaves its prefix unreported, so the next writes it whole.
        """
        record = measure(protocol, body, mode=self.mode)
        if record is not None and not emit(self._line(record)):
            with self._lock:
                self._seen.discard(record["fp"])

    def _line(self, record: dict[str, Any]) -> bytes:
        with self._lock:
            if record["fp"] in self._seen:
                return record_line({"v": RECORD_VERSION, "fp": record["fp"], "repeat": True})
            if len(self._seen) >= MAX_REMEMBERED_PREFIXES:
                self._seen.clear()
            self._seen.add(record["fp"])
        return record_line(record)


MAX_PENDING_RECORDS = 64
#: As long as an answer's end waits for its request's record to be written.
RECORD_WAIT_S = 0.5


class RecordWriter:
    """Records written on one descriptor from a thread of their own.

    A full pipe nobody reads stalls this writer. One wait for it runs to its limit, and no
    other starts until the writer is past the record that wait was for. The thread starts
    with the first record, in the service process, after the fork.
    """

    def __init__(self, fd: int = 2) -> None:
        self._fd = fd
        self._queue: queue.Queue[bytes] = queue.Queue(MAX_PENDING_RECORDS)
        self._started = False
        #: Guards the counts, and tells of each record written.
        self._progress = threading.Condition()
        self._queued = 0
        self._written = 0
        #: The last record a wait ran out on.
        self._given_up = 0
        #: The number of the record each thread queued last.
        self._own = threading.local()

    def put(self, line: bytes) -> bool:
        """Queue ``line``; False when it was dropped instead."""
        with self._progress:
            if not self._started:
                threading.Thread(target=self._run, name="prefix-records", daemon=True).start()
                self._started = True
            try:
                self._queue.put_nowait(line)
            except queue.Full:
                return False
            self._queued += 1
            self._own.number = self._queued
        return True

    def flush(self, limit: float) -> None:
        """Wait until the record this thread queued last is written, or ``limit`` seconds."""
        number = getattr(self._own, "number", 0)
        with self._progress:
            if self._written < self._given_up:
                return
            if not self._progress.wait_for(lambda: self._written >= number, limit):
                self._given_up = number

    def _run(self) -> None:
        while True:
            view = memoryview(self._queue.get())
            try:
                while view:
                    view = view[os.write(self._fd, view) :]
            except OSError:
                pass  # A closed stderr: the record is lost, never a request.
            with self._progress:
                self._written += 1
                self._progress.notify_all()


_RECORDS = RecordWriter()


def emit_record(line: bytes) -> bool:
    """Queue one request-prefix record for stderr; False when it was dropped."""
    return _RECORDS.put(line)


def flush_records() -> None:
    """Wait, at most :data:`RECORD_WAIT_S`, until this thread's last record is on stderr."""
    _RECORDS.flush(RECORD_WAIT_S)


def request_key(body: dict[str, Any]) -> bytes:
    """The same for each try of a request. The end of its conversation tells it apart."""
    items = body.get("messages") or body.get("input") or ""
    return hashlib.sha256(json.dumps([len(items), items[-2:]]).encode()).digest()


def seconds_to_wait(response: http.client.HTTPResponse) -> int | None:
    """When the provider says to try again: ``Retry-After`` in both its forms, or in ms.

    At least a second, since Codex tries again at once at zero until its tries are used up.
    """
    after = (response.getheader("retry-after") or "").strip()
    try:
        if after[:1].isalpha():
            seconds = parsedate_to_datetime(after).timestamp() - time.time()
        elif after:
            seconds = float(after)
        else:
            seconds = float(response.getheader("retry-after-ms") or "nan") / 1000
        return max(1, math.ceil(seconds))
    except (ValueError, OverflowError):
        return None


class CodexWaits:
    """What Codex is told at each 429 of a request about when to try again. Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        #: Until when each request may be tried again, and the tries granted so far.
        self._requests: dict[bytes, tuple[float, int]] = {}

    def __bool__(self) -> bool:
        """Whether any request waits, so that an answer need not be looked up."""
        return bool(self._requests)

    def wait(self, key: bytes, said: int | None) -> int | None:
        """The seconds until the next try, or ``None`` to have the turn fail now.

        ``said`` is the provider's own wait. A short one is lengthened from try to try.
        """
        now = time.monotonic()
        with self._lock:
            ends, tries = self._requests.get(key, (-math.inf, 0))
            if now > ends + CODEX_RETRY_GRACE_S:
                ends, tries = now + MAX_CODEX_WAIT_S, 0
            left = int(ends - now)
            seconds = 0
            if tries < len(CODEX_WAITS_S):
                seconds = max(said or 0, min(CODEX_WAITS_S[tries], left))
            if not 1 <= seconds <= left:
                self._requests.pop(key, None)
                return None
            self._requests[key] = (ends, tries + 1)
            if len(self._requests) > MAX_CODEX_WAITS:
                del self._requests[next(iter(self._requests))]
            return seconds

    def answered(self, key: bytes) -> None:
        """Forget the waits of a request that got its answer."""
        with self._lock:
            self._requests.pop(key, None)


def shutdown_socket(sock: socket.socket | None) -> None:
    """End both directions of ``sock`` now, if there is one."""
    if sock is not None:
        with contextlib.suppress(OSError):
            # Without taking its TLS layer off first: another thread may be using it.
            socket.socket.shutdown(sock, socket.SHUT_RDWR)


def body_pieces(body: bytes) -> Iterator[memoryview]:
    """``body`` for ``http.client`` to send piece by piece.

    A plain socket's ``sendall`` counts its timeout over all it is given.
    """
    view = memoryview(body)
    for start in range(0, len(view), SEND_PIECE_BYTES):
        yield view[start : start + SEND_PIECE_BYTES]


class FinalAnswer(http.client.HTTPResponse):
    """An answer without the interim ones before it, such as 103.

    ``http.client`` reads past a 100 alone and returns any other as if it were the answer.
    """

    def _read_status(self) -> tuple[str, int, str]:
        while True:
            # typeshed leaves this method out.
            version, status, reason = super()._read_status()  # type: ignore[misc]
            if not 101 < status < 200:
                return version, status, reason
            http.client.parse_headers(self.fp)


def early_answer(connection: http.client.HTTPConnection) -> http.client.HTTPResponse | None:
    """What the upstream answered to a request that could not be sent whole, if anything.

    A server may refuse a request from its headers (413, 429) and close without reading the
    rest, which fails the send. The connection cannot be used again.
    """
    sock = connection.sock
    if sock is None:
        return None
    try:
        sock.settimeout(EARLY_ANSWER_TIMEOUT_S)
        response = connection.getresponse()
        sock.settimeout(IDLE_TIMEOUT_S)
    except (OSError, http.client.HTTPException):
        return None
    return response


def closed_while_idle(sock: socket.socket | None) -> bool:
    """Whether an idle upstream connection was closed (or spoke out of turn).

    Anything readable is its end, except TLS records that carry no data (a TLS 1.3
    server's late session ticket), which a non-blocking read consumes.
    """
    if sock is None:
        return True
    try:
        readable, _, _ = select.select([sock], [], [], 0)
    except (OSError, ValueError):
        return True
    if not readable:
        return False
    if not isinstance(sock, ssl.SSLSocket):
        return True
    timeout = sock.gettimeout()
    try:
        sock.setblocking(False)
        sock.recv(1)
    except ssl.SSLWantReadError:
        return False
    except OSError:
        return True
    finally:
        with contextlib.suppress(OSError):
            sock.settimeout(timeout)
    return True


def watch_client(
    client: socket.socket, upstream: socket.socket | None, done: threading.Event
) -> None:
    """Until ``done``, the CLI's close cancels the request: ``upstream`` is shut down."""

    def cancel() -> None:
        if not done.is_set():
            shutdown_socket(upstream)

    when_client_leaves(client, done, cancel)


def when_client_leaves(
    client: socket.socket, done: threading.Event, cancel: Callable[[], None]
) -> None:
    """Until ``done``, call ``cancel`` once the CLI closes its connection."""
    threading.Thread(
        target=_cancel_when_client_leaves,
        args=(client, done, cancel),
        name="client-watch",
        daemon=True,
    ).start()


def _cancel_when_client_leaves(
    client: socket.socket, done: threading.Event, cancel: Callable[[], None]
) -> None:
    """Cancel the upstream request the moment the CLI closes its own.

    The request has been read whole, so the socket turning readable with no data is its
    close. The next write would notice only after the upstream's next byte.
    """
    while not done.is_set():
        try:
            readable, _, _ = select.select([client], [], [], 0.25)
            if readable and not client.recv(1, socket.MSG_PEEK):
                break
        except (OSError, ValueError):
            break
        if readable:
            # A pipelined request, not a close: do not spin on it.
            time.sleep(0.25)
    else:
        return
    cancel()


class LoopbackServer(ThreadingHTTPServer):
    """A member's loopback service, on the socket the launcher bound."""

    daemon_threads = True

    def __init__(
        self,
        sock: socket.socket,
        handler: type[BaseHTTPRequestHandler],
        log: Callable[[str], None],
    ) -> None:
        super().__init__(("127.0.0.1", 0), handler, bind_and_activate=False)
        self.socket.close()
        self.socket = sock
        self.server_address = sock.getsockname()
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]
        self._log = log

    def handle_error(self, request: Any, client_address: Any) -> None:
        """One line for a request that failed past its own handling."""
        self._log("a request ended early")

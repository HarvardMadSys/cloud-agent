"""The launcher and loopback service a member runs beside its CLI.

On a translated plan the service translates; on a direct plan it forwards the CLI's
requests unchanged (:mod:`cloud_agent_host.model_passthrough`). In both it writes one
record per model request on the CLI's stderr (:mod:`cloud_agent_shared.request_prefix`).

A host starts a member as ``python3 -I model-protocol-translator.pyz <CLI argv ...>`` with
the upstream and the member's token in ``AGENT_COMPAT_*``, never argv. The launcher binds
``127.0.0.1`` on a free port, forks the service, waits until it reports it is serving, then
replaces itself with the CLI, so the process in the pidfile, reaped by UID, *is* the CLI.
Before the exec it writes the loopback origin and token over their placeholders, and
removes every ``AGENT_COMPAT_*`` variable, the upstream key among them.

The service is bound at launch to one client protocol, upstream URL, key, model and
reasoning level; a request cannot choose any of them. It answers only the client's own
endpoint, and only to a caller presenting the member's token: siblings share the loopback
interface, so the address alone protects nothing. It exits with the CLI, so no listener
holding the key outlives the member's process, and when the CLI closes a request the
upstream request is closed at once.

Upstream calls use the system trust store, no proxy and no redirect. Of an upstream's error
the CLI gets the status, when to try again, and whether the model's context is full, but no
text: it may echo the key. Claude Code is also told the longest answer a model gives, and
asks for that. Only what kind of thing happened is logged. A model request is sent once, and
the CLI's own retry decides. The exceptions are a request that the provider refused because
its model reads no images, sent again without them, one refused for the name of
``max_tokens``, sent again with ``max_completion_tokens``, and one refused for want of the
model's earlier reasoning, sent again with it.

This module runs only in the sandbox, from the zipapp ``compat_helper`` builds, so it
imports the standard library, ``cloud_agent_shared`` and, of the host, only the
passthrough. A passthrough launch holds no secret, and if its service cannot start the CLI
reaches its origin directly: a measurement never stops a turn.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import hmac
import http.client
import json
import math
import os
import queue
import select
import signal
import socket
import ssl
import sys
import threading
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import chain
from typing import TYPE_CHECKING, Any, NoReturn
from urllib.parse import urlsplit

from cloud_agent_host.model_request_log import RequestLog
from cloud_agent_shared.protocol_compat import (
    ANTHROPIC_MESSAGES,
    CATALOG_PLACEHOLDER,
    CHAT_COMPLETIONS,
    CLIENTS,
    ENV_CLIENT,
    ENV_MODEL,
    ENV_REASONING_EFFORT,
    ENV_TOKEN,
    ENV_UPSTREAM_KEY,
    ENV_UPSTREAM_RELAY,
    ENV_UPSTREAM_URL,
    LAUNCH_ENV,
    ORIGIN_PLACEHOLDER,
    PASSTHROUGH,
    RESPONSES,
    TOKEN_PLACEHOLDER,
    refusals,
    upstream_port,
    upstream_scheme,
)
from cloud_agent_shared.protocol_compat.codex_models import CATALOG
from cloud_agent_shared.protocol_compat.gate import CompatRejected, Prepared, prepare
from cloud_agent_shared.protocol_compat.kept_answers import KeptAnswers, reasoning_of
from cloud_agent_shared.protocol_compat.stream import ClientStream, client_error, client_response
from cloud_agent_shared.protocol_compat.tool_images import without_images
from cloud_agent_shared.request_prefix import RECORD_VERSION, measure, record_line

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, MutableMapping

    from cloud_agent_host.model_request_log import ModelRequest
    from cloud_agent_shared.protocol_compat.namespaces import ToolNames

MIN_TOKEN_CHARS = 32
MAX_EFFORT_CHARS = 16

CLIENT_PATHS = {RESPONSES: "/v1/responses", ANTHROPIC_MESSAGES: "/v1/messages"}

MAX_REQUEST_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
#: How long a provider may keep one request waiting without data, all tries of the CLI
#: together. A CLI that hears comments waits on, so without this limit a provider that lost
#: the request would hold the turn until its time is up.
MAX_QUIET_S = 1800.0
#: The same for one try. What is left lets a provider that only lost the request answer.
#: Claude Code itself gives up later (``CLAUDE_STREAM_IDLE_TIMEOUT_MS`` in its adapter).
MAX_QUIET_TRY_S = 1500.0
#: Longer than a CLI pauses between two tries. The same request later than this is a new one.
#: Until then it is refused, since Claude Code asks a few more times after a refusal.
SAME_REQUEST_S = 120.0
#: The unanswered requests remembered at once, the oldest dropped first.
MAX_UNANSWERED = 64
CONNECT_TIMEOUT_S = 30.0
#: A request's body is sent in pieces of this size, each with the connection's timeout, so
#: that a slow link has time for a large one and an upstream that stops reading is given up.
SEND_PIECE_BYTES = 64 * 1024
#: How long an answer may take that the upstream gave before it stopped taking the request:
#: it has arrived by then, if there is one.
EARLY_ANSWER_TIMEOUT_S = 1.0
#: Silence allowed mid-answer (a long thinking pause).
IDLE_TIMEOUT_S = 900.0
#: How long the text of a refusal may take, and how much of it is read.
REFUSAL_TIMEOUT_S = 5.0
MAX_REFUSAL_BYTES = 64 * 1024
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
#: How long, and over how many payloads, a stream that says nothing yet is held back.
OPENING_S = 10.0
MAX_OPENING_PAYLOADS = 256
_STREAM_ERRORS = (OSError, http.client.HTTPException, ValueError)
MAX_IDLE_CONNECTIONS = 4
#: Under the five seconds uvicorn (the model relay, and many self-hosted Chat servers)
#: keeps an idle connection: a request sent as the server closes it is lost.
MAX_IDLE_S = 4.0
#: How long the rest of a kept stream may take after ``[DONE]``, in all; past this its
#: connection is closed instead of kept.
DRAIN_TIMEOUT_S = 0.1
MAX_DRAIN_BYTES = 4096
_PR_SET_PDEATHSIG = 1
#: What CPython ignores from its start. An ignored signal stays ignored across exec, so a
#: CLI started from here without the defaults restored would pass that on to every command
#: it runs, where a write past ``ulimit -f`` fails instead of killing the writer.
_PYTHON_IGNORED = (signal.SIGPIPE, signal.SIGXFSZ)

#: Replaced only by in-process test code, never by a launch variable or a request.
UPSTREAM_CONNECTION: Callable[..., http.client.HTTPConnection] = http.client.HTTPSConnection
#: The host's model relay is the one upstream reached in the clear.
RELAY_CONNECTION: Callable[..., http.client.HTTPConnection] = http.client.HTTPConnection


class LaunchError(Exception):
    """The trusted launch is missing or malformed; nothing is started."""


@dataclass(frozen=True)
class Binding:
    """The one upstream, key and model this member's service may use."""

    client: str
    host: str
    port: int
    path: str
    model: str
    api_key: str = field(repr=False)
    token: str = field(repr=False)
    #: Empty is Auto.
    reasoning_effort: str = ""
    #: False only for the host's model relay; ``api_key`` is then a placeholder.
    tls: bool = True

    @classmethod
    def from_launch(cls, env: MutableMapping[str, str], argv: list[str]) -> Binding:
        """Take the launch variables out of ``env``."""
        values = {name: env.pop(name, "") for name in LAUNCH_ENV}
        client, url, key = values[ENV_CLIENT], values[ENV_UPSTREAM_URL], values[ENV_UPSTREAM_KEY]
        model, token = values[ENV_MODEL], values[ENV_TOKEN]
        if client not in CLIENTS or not key or not model or len(token) < MIN_TOKEN_CHARS:
            raise LaunchError("incomplete model protocol compatibility launch")
        if any(TOKEN_PLACEHOLDER in arg for arg in argv):
            raise LaunchError("a token never goes in a process argument")
        effort = values[ENV_REASONING_EFFORT]
        if effort and not (
            len(effort) <= MAX_EFFORT_CHARS and effort.isascii() and effort.isalpha()
        ):
            raise LaunchError("a reasoning level is one plain word")
        parts = urlsplit(url)
        scheme = upstream_scheme(values[ENV_UPSTREAM_RELAY], parts.scheme)
        if not scheme or not parts.hostname or parts.query or parts.fragment:
            raise LaunchError("the upstream must be a plain https URL, or the host's model relay")
        return cls(
            client=client,
            host=parts.hostname,
            port=upstream_port(scheme, parts.port),
            tls=scheme == "https",
            path=parts.path.rstrip("/") + "/chat/completions",
            model=model,
            api_key=key,
            token=token,
            reasoning_effort=effort,
        )


def _log(category: str) -> None:
    """One line on stderr naming what happened; never a body, key or token."""
    print(f"model-protocol-translator: {category}", file=sys.stderr, flush=True)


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


class _ClientGone(Exception):
    """The CLI closed its connection: a cancelled request."""


def request_key(body: dict[str, Any]) -> bytes:
    """The same for each try of a request. The end of its conversation tells it apart."""
    items = body.get("messages") or body.get("input") or ""
    return hashlib.sha256(json.dumps([len(items), items[-2:]]).encode()).digest()


class _Wait:
    """One try of a request, and how long its provider has sent no data."""

    def __init__(self, patience: _Patience, key: bytes, limit: float) -> None:
        self.limit = limit
        self._patience = patience
        self._key = key
        self._heard = time.monotonic()
        self._ended = False

    def heard(self) -> None:
        self._heard = time.monotonic()

    def quiet(self) -> float:
        return time.monotonic() - self._heard

    def end(self, *, answered: bool) -> None:
        """Count the try, once: before the CLI hears of its end, and so can start another."""
        if not self._ended:
            self._ended = True
            self._patience.count(self._key, None if answered else self.quiet())


class _Patience:
    """The time that providers have kept each unanswered request waiting. Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        #: The silence of a request's tries, and when the last of them ended.
        self._spent: dict[bytes, tuple[float, float]] = {}

    def begin(self, key: bytes) -> _Wait | None:
        """Another try, or ``None`` once the time is used up."""
        with self._lock:
            spent, ended = self._spent.get(key, (0.0, 0.0))
            if time.monotonic() - ended > SAME_REQUEST_S:
                spent = 0.0
                self._spent.pop(key, None)
        # A moment is no use to anyone.
        left = MAX_QUIET_S - spent
        return _Wait(self, key, min(left, MAX_QUIET_TRY_S)) if left >= 1 else None

    def count(self, key: bytes, quiet: float | None) -> None:
        """Add the silence of a try; ``None`` for one that was answered."""
        with self._lock:
            spent, _ended = self._spent.pop(key, (0.0, 0.0))
            if quiet is not None:
                self._spent[key] = (spent + quiet, time.monotonic())
                if len(self._spent) > MAX_UNANSWERED:
                    del self._spent[next(iter(self._spent))]


def _sse_payloads(
    response: http.client.HTTPResponse, exchange: _Exchange
) -> Iterator[dict[str, Any] | None]:
    """Each JSON ``data:`` payload of the upstream stream, up to ``[DONE]`` and no further.

    ``None`` for a comment, which a provider sends to show that it is still at work.
    ``ValueError`` for an unreadable line: the answer is then unreadable, never shorter.
    ``TimeoutError`` when lines but no payload came for as long as the exchange's
    wait allows.
    """
    wait = exchange.wait
    while True:
        line = response.readline(MAX_LINE_BYTES + 1)
        if not line:
            return
        exchange.request.received(line)
        if len(line) > MAX_LINE_BYTES:
            raise ValueError("upstream line too long")
        text = line.decode("utf-8").strip()
        if not text.startswith("data:"):
            if wait.quiet() > wait.limit:
                raise TimeoutError("the upstream sent no data")
            if text.startswith(":"):
                yield None
            continue
        data = text[5:].strip()
        if data == "[DONE]":
            # An upstream holding the connection open must not keep the client waiting.
            return
        payload = json.loads(data)
        if not isinstance(payload, dict):
            raise ValueError("upstream payload is not an object")
        wait.heard()
        yield payload


def _upstream_status(status: int) -> int:
    # A redirect is not followed.
    return 502 if 300 <= status < 400 else status


def _says_nothing(payload: dict[str, Any] | None) -> bool:
    """Whether a payload is a comment or a chunk without a piece of the answer."""
    if payload is None:
        return True
    choices = payload.get("choices")
    if payload.get("error") is not None or not isinstance(choices, list):
        return False
    for choice in choices:
        delta = choice.get("delta") if isinstance(choice, dict) else None
        if not isinstance(delta, dict) or choice.get("finish_reason") is not None:
            return False
        if any(value for name, value in delta.items() if name != "role"):
            return False
    return True


def _opening(payloads: Iterator[dict[str, Any] | None]) -> list[dict[str, Any] | None]:
    """The payloads up to the first that says something, which is where an error can be.

    OpenRouter and DeepSeek send comments first. A provider that goes on with them is not
    waited for: the CLI must hear of it.
    """
    started = time.monotonic()
    opening: list[dict[str, Any] | None] = []
    with contextlib.suppress(*_STREAM_ERRORS):
        for payload in payloads:
            opening.append(payload)
            if (
                not _says_nothing(payload)
                or len(opening) >= MAX_OPENING_PAYLOADS
                or time.monotonic() - started > OPENING_S
            ):
                break
    return opening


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


class _Once:
    """An action for whichever of two threads comes first."""

    def __init__(self, action: Callable[[], None]) -> None:
        self._action = action
        self._lock = threading.Lock()
        self._done = False

    def __call__(self) -> None:
        with self._lock:
            if not self._done:
                self._done = True
                self._action()

    def prevent(self) -> bool:
        """Keep the action from happening; whether it had not happened yet."""
        with self._lock:
            before, self._done = self._done, True
            return not before


class _Change(StrEnum):
    """What the provider's refusal of a request shows how to send it again."""

    NO_IMAGES = "the model reads no images: asking again without them"
    COMPLETION_TOKENS = "the model takes max_completion_tokens: asking again with that name"
    REASONING = "the model wants its earlier reasoning back: asking again with it"
    SIGNATURE = "the model misses a call's signature: asking again with a placeholder"


class _AskAgain(Exception):
    """The provider refused a request for what ``change`` changes."""

    def __init__(self, change: _Change) -> None:
        super().__init__(change)
        self.change = change


class _Handler(BaseHTTPRequestHandler):
    """One request from the CLI: authenticate, gate, translate, relay."""

    server: _Server
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:
        """Silence the default access log: request lines may carry query strings."""
        del args

    def _send_json(
        self, status: int, body: dict[str, Any], headers: dict[str, str] | None = None
    ) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.send_header("connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def _error(self, status: int, message: str) -> None:
        self._send_json(status, client_error(self.server.binding.client, status, message))

    def _write(self, frames: list[str]) -> None:
        try:
            for frame in frames:
                self.wfile.write(frame.encode())
            self.wfile.flush()
        except OSError as exc:
            raise _ClientGone from exc

    def _authorized(self) -> bool:
        presented = self.headers.get("x-api-key") or ""
        bearer = self.headers.get("authorization") or ""
        if bearer[:7].lower() == "bearer ":
            presented = presented or bearer[7:].strip()
        return hmac.compare_digest(presented.encode(), self.server.binding.token.encode())

    def _read_body(self) -> Any:
        if self.headers.get("transfer-encoding"):
            raise CompatRejected("Send the request with a Content-Length.", status=411)
        try:
            length = int(self.headers.get("content-length") or "")
        except ValueError:
            raise CompatRejected("Send the request with a Content-Length.", status=411) from None
        if not 0 < length <= MAX_REQUEST_BYTES:
            raise CompatRejected("The request is too large to translate.", status=413)
        try:
            return json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            raise CompatRejected("The request body is not JSON.") from None

    def do_GET(self) -> None:
        """No resource is served except the client's own POST endpoint."""
        self._refuse_other()

    def do_HEAD(self) -> None:
        """The CLI's connection warm-up; nothing is served here."""
        self._refuse_other()

    def _refuse_other(self) -> None:
        if not self._authorized():
            self._error(401, "This endpoint needs the member's token.")
            return
        self._error(404, "Not found.")

    def do_POST(self) -> None:
        """Translate one request onto the bound upstream and relay its answer."""
        binding = self.server.binding
        if not self._authorized():
            _log("refused an unauthenticated request")
            self._error(401, "This endpoint needs the member's token.")
            return
        if self.path.split("?", 1)[0] != CLIENT_PATHS[binding.client]:
            self._error(404, "Not found.")
            return
        try:
            body = self._read_body()
            prepared = prepare(binding.client, body, binding.model, binding.reasoning_effort)
        except CompatRejected as rejected:
            _log(f"refused a request ({rejected.status})")
            self._error(rejected.status, rejected.message)
            return
        self.server.note_left_out(prepared.left_out)
        self._measure(body)
        try:
            self._relay(prepared, body)
        except _ClientGone:
            _log("the client closed the request")

    def _measure(self, body: Any) -> None:
        """Record what the CLI's request sends ahead of the conversation; never fail it."""
        try:
            self.server.meter.report(self.server.binding.client, body, emit_record)
        except Exception:
            return

    def _changed(
        self, chat: dict[str, Any], change: _Change, prepared: Prepared
    ) -> dict[str, Any] | None:
        """``chat`` with ``change``; ``None`` when it holds nothing to change."""
        if change is _Change.NO_IMAGES:
            return without_images(chat)
        if change is _Change.REASONING:
            return self.server.answers.given_back(chat, prepared.reasoning)
        if change is _Change.SIGNATURE:
            return self.server.answers.signed(chat, lost=True)
        if chat.get("max_tokens") is None:
            return None
        named = {name: value for name, value in chat.items() if name != "max_tokens"}
        return {**named, "max_completion_tokens": chat["max_tokens"]}

    def _relay(self, prepared: Prepared, body: dict[str, Any]) -> None:
        needed = set(self.server.changes)
        while True:  # once more for each kind of change at most
            sent = self.server.answers.signed(prepared.chat) or prepared.chat
            for change in needed:
                sent = self._changed(sent, change, prepared) or sent
            try:
                if self._ask(sent, body, prepared, needed):
                    # Only an answer proves it: another reason would refuse this request too.
                    self.server.changes |= needed
                return
            except _AskAgain as refused:
                _log(refused.change)
                needed.add(refused.change)

    def _ask(
        self,
        chat: dict[str, Any],
        body: dict[str, Any],
        prepared: Prepared,
        made: set[_Change],
    ) -> bool:
        """Send one request and relay its answer; whether there was a whole one.

        A refusal that a change not yet ``made`` answers raises ``_AskAgain`` and is not relayed.
        """
        binding = self.server.binding
        streaming = bool(chat.get("stream"))
        patience = self.server.patience
        key = request_key(body)
        wait = patience.begin(key)
        if wait is None:
            _log("the provider kept this request waiting for too long")
            # 400, at which Codex stops.
            waited = f"{MAX_QUIET_S / 60:.0f} minutes"
            self._error(400, f"The model provider sent no answer for {waited}.")
            return False
        sent = json.dumps(chat).encode()
        request = self.server.requests.begin(CHAT_COMPLETIONS, request_bytes=len(sent))
        request.model = binding.model
        exchange = _Exchange(self.server.upstream, self.connection, wait, request)
        try:
            try:
                response = exchange.send(
                    binding.path,
                    sent,
                    {
                        "authorization": f"Bearer {binding.api_key}",
                        "content-type": "application/json",
                        "accept": "text/event-stream" if streaming else "application/json",
                        "user-agent": "cloud-agent-model-protocol-translator/1",
                    },
                )
            except (OSError, http.client.HTTPException):
                _log("the provider could not be reached")
                _record_unanswered(exchange)
                self._error(502, "The model provider could not be reached.")
                return False
            if response.status >= 300:
                possible = {c for c in _Change if c not in made}
                possible = {c for c in possible if self._changed(chat, c, prepared) is not None}
                self._refuse(response, body, exchange, possible)
                return False
            self.server.codex_waits.answered(key)
            if streaming:
                return self._relay_stream(response, body, prepared.names, exchange)
            return self._relay_json(response, body, prepared.names, exchange)
        except _ClientGone:
            request.end("cancelled")
            raise
        finally:
            request.end("cancelled" if exchange.cancelled else "failed")
            exchange.close()
            wait.end(answered=False)

    def _refuse(
        self,
        response: http.client.HTTPResponse,
        body: dict[str, Any],
        exchange: _Exchange,
        possible: set[_Change],
    ) -> None:
        client = self.server.binding.client
        status = response.status
        _log(f"the provider answered HTTP {status}")
        for_images = _Change.NO_IMAGES in possible and status in refusals.NO_IMAGE_STATUSES
        if for_images or status in refusals.STATUSES:
            said = exchange.read_refusal()
            full = refusals.full_context(said) if status in refusals.STATUSES else None
            if full is not None:
                _record_unanswered(exchange)
                self._refuse_full(full, body)
                return
            if for_images and refusals.takes_no_images(said):
                raise _AskAgain(_Change.NO_IMAGES)
            if _Change.COMPLETION_TOKENS in possible and refusals.takes_completion_tokens(said):
                raise _AskAgain(_Change.COMPLETION_TOKENS)
            if _Change.REASONING in possible and refusals.wants_reasoning(said):
                raise _AskAgain(_Change.REASONING)
            if _Change.SIGNATURE in possible and refusals.wants_signature(said):
                raise _AskAgain(_Change.SIGNATURE)
            if message := refusals.longest_answer(said, body.get("max_tokens")):
                _log("the model gives no answer this long")
                _record_unanswered(exchange)
                self._send_json(400, client_error(client, 400, message))
                return
        shown = _upstream_status(status)
        plain = f"The model provider answered HTTP {status}."
        wait = seconds_to_wait(response)
        if client == RESPONSES:
            # At a 5xx Codex has waits of its own, and tries up to 42 times.
            waits = status == 429 and not refusals.quota_used_up(exchange.read_refusal())
            wait = self.server.codex_waits.wait(request_key(body), wait) if waits else None
        headers = {} if wait is None else {"retry-after": str(wait)}
        _record_unanswered(exchange)
        self._send_json(shown, client_error(client, shown, plain), headers)

    def _refuse_full(self, full: refusals.FullContext, body: dict[str, Any]) -> None:
        client = self.server.binding.client
        _log("the model's context is full")
        message = full.message(client, body.get("max_tokens"))
        self._send_json(400, client_error(client, 400, message, refusals.CODE))

    def _relay_stream(
        self,
        response: http.client.HTTPResponse,
        body: dict[str, Any],
        names: ToolNames | None,
        exchange: _Exchange,
    ) -> bool:
        binding = self.server.binding
        payloads = _sse_payloads(response, exchange)
        begin = _Once(self._begin_stream)
        opening: list[dict[str, Any] | None] = []
        if binding.client == ANTHROPIC_MESSAGES:
            # Claude Code summarizes the conversation at a refusal, not at an error in an
            # answer. The timer begins the answer when the provider falls silent here.
            timer = threading.Timer(OPENING_S, begin)
            timer.daemon = True
            timer.start()
            opening = _opening(payloads)
            timer.cancel()
            full = refusals.full_context_in(opening[-1]) if opening else None
            if full is not None and begin.prevent():
                _record_unanswered(exchange)
                self._refuse_full(full, body)
                return False
        begin()
        stream = ClientStream(binding.client, model=binding.model, request_body=body, names=names)
        try:
            for payload in chain(opening, payloads):
                # Without an event for five minutes Codex takes the answer for lost and asks
                # again, so whatever the provider sends must reach it as one.
                self._write((payload and stream.feed(payload)) or stream.keepalive())
        except _STREAM_ERRORS:
            stream.fail()
            _log("the provider's stream broke off or could not be read")
        if stream.succeeded:
            # Before the CLI's answer ends, so its next request finds both kept.
            exchange.keep()
            self.server.keep_answer(stream.answer)
        exchange.wait.end(answered=stream.succeeded)
        if not stream.succeeded:
            _record_unanswered(exchange)
        self._write(stream.finish())
        if not stream.succeeded:
            _log("the provider's stream did not finish")
        return stream.succeeded

    def _begin_stream(self) -> None:
        self.close_connection = True
        # A CLI that has gone is noticed at the first event.
        with contextlib.suppress(OSError):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.send_header("connection", "close")
            self.end_headers()

    def _relay_json(
        self,
        response: http.client.HTTPResponse,
        body: dict[str, Any],
        names: ToolNames | None,
        exchange: _Exchange,
    ) -> bool:
        binding = self.server.binding
        try:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            exchange.request.received(raw)
            chat = json.loads(raw) if len(raw) <= MAX_RESPONSE_BYTES else None
        except (OSError, http.client.HTTPException, ValueError):
            chat = None
        full = refusals.full_context_in(chat) if isinstance(chat, dict) else None
        if full is not None:
            _record_unanswered(exchange)
            self._refuse_full(full, body)
            return False
        answer = (
            client_response(
                binding.client, chat, model=binding.model, request_body=body, names=names
            )
            if isinstance(chat, dict)
            else None
        )
        if answer is None:
            _log("the provider's answer was unreadable or unfinished")
            _record_unanswered(exchange)
            self._error(502, "The model provider's answer could not be read.")
            return False
        exchange.keep()
        said = isinstance(chat, dict) and chat["choices"][0]["message"]
        if isinstance(said, dict):
            self.server.keep_answer({**said, "reasoning_content": reasoning_of(said)})
        self._send_json(200, answer)
        return True


def _record_unanswered(exchange: _Exchange) -> None:
    """Record a request that got no answer, before the CLI is told and can end its turn."""
    exchange.request.end("cancelled" if exchange.cancelled else "failed")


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

    _watch(client, done, cancel)


def _watch(client: socket.socket, done: threading.Event, cancel: Callable[[], None]) -> None:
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


class _UpstreamPool:
    """The service's idle connections to its one upstream, the last one kept used first.

    Thread-safe.
    """

    def __init__(self, binding: Binding, tls: ssl.SSLContext) -> None:
        self._binding = binding
        self._tls = tls
        #: ``(kept at, connection)``, oldest first.
        self._idle: list[tuple[float, http.client.HTTPConnection]] = []
        self._lock = threading.Lock()
        #: ``(due, cancel)`` for each drain, in the order they began.
        self._drains: queue.SimpleQueue[tuple[float, Callable[[], None]]] = queue.SimpleQueue()
        self._cutter: threading.Thread | None = None

    def take(self) -> http.client.HTTPConnection:
        """A kept connection still fit to use, else a new one, which connects when it sends."""
        stale: list[http.client.HTTPConnection] = []
        chosen = None
        with self._lock:
            horizon = time.monotonic() - MAX_IDLE_S
            while self._idle and self._idle[0][0] <= horizon:
                stale.append(self._idle.pop(0)[1])
            while self._idle and chosen is None:
                connection = self._idle.pop()[1]
                if closed_while_idle(connection.sock):
                    stale.append(connection)
                else:
                    chosen = connection
        _close_all(stale)
        return chosen if chosen is not None else self._open()

    def give(self, connection: http.client.HTTPConnection) -> None:
        """Keep ``connection``, its last answer read to the end, for a later request."""
        evicted: list[http.client.HTTPConnection] = []
        with self._lock:
            self._idle.append((time.monotonic(), connection))
            while len(self._idle) > MAX_IDLE_CONNECTIONS:
                evicted.append(self._idle.pop(0)[1])
        _close_all(evicted)

    def bound_drain(self, cancel: Callable[[], None]) -> None:
        """Call ``cancel`` ``DRAIN_TIMEOUT_S`` from now; it changes nothing once settled.

        The socket's timeout bounds each read, not the drain. Every drain gets the same
        time, so they fall due in order and one thread serves them all.
        """
        with self._lock:
            self._drains.put((time.monotonic() + DRAIN_TIMEOUT_S, cancel))
            if self._cutter is None:
                self._cutter = threading.Thread(
                    target=self._cut_off_drains, name="drain-cutoff", daemon=True
                )
                self._cutter.start()

    def _cut_off_drains(self) -> None:
        while True:
            try:
                due, cancel = self._drains.get(timeout=MAX_IDLE_S)
            except queue.Empty:
                # The cutter leaves, and the next drain starts another. Drains are
                # queued under the lock, so none is left without one.
                with self._lock:
                    if self._drains.empty():
                        self._cutter = None
                        return
                continue
            time.sleep(max(0.0, due - time.monotonic()))
            cancel()

    def _open(self) -> http.client.HTTPConnection:
        binding = self._binding
        connection = (
            UPSTREAM_CONNECTION(
                binding.host, binding.port, timeout=CONNECT_TIMEOUT_S, context=self._tls
            )
            if binding.tls
            else RELAY_CONNECTION(binding.host, binding.port, timeout=CONNECT_TIMEOUT_S)
        )
        connection.response_class = FinalAnswer
        return connection


def _close_all(connections: list[http.client.HTTPConnection]) -> None:
    for connection in connections:
        with contextlib.suppress(OSError):
            connection.close()


class _Exchange:
    """One model request on an upstream connection, from its send until it is settled.

    Settled either kept, its whole answer read before the CLI left, or closed. The CLI's
    close, or an overlong drain, shuts the upstream socket down at once.
    """

    def __init__(
        self, pool: _UpstreamPool, client: socket.socket, wait: _Wait, request: ModelRequest
    ) -> None:
        self.wait = wait
        self.request = request
        self._pool = pool
        self._client = client
        self._connection = pool.take()
        self._socket: socket.socket | None = None
        self._response: http.client.HTTPResponse | None = None
        self._settled = threading.Event()
        self._lock = threading.Lock()
        self._cancelled = False
        self._sent = False
        self._kept = False

    def send(self, path: str, body: bytes, headers: dict[str, str]) -> http.client.HTTPResponse:
        """Send the request, once, and wait for the head of its answer."""
        if self._connection.sock is None:
            self._connection.connect()
        # ``http.client`` hands a close-delimited answer's socket to the response.
        self._socket = self._connection.sock
        _watch(self._client, self._settled, self._cancel)
        try:
            self._connection.request(
                "POST",
                path,
                body=body_pieces(body),
                headers={**headers, "content-length": str(len(body))},
            )
        except (OSError, http.client.HTTPException):
            self._response = early_answer(self._connection)
            if self._response is None:
                raise
            return self._answered(self._response)
        self._sent = True
        if self._socket is not None:
            self._socket.settimeout(min(IDLE_TIMEOUT_S, self.wait.limit))
        self._response = self._connection.getresponse()
        return self._answered(self._response)

    def _answered(self, response: http.client.HTTPResponse) -> http.client.HTTPResponse:
        self.request.answered(response.status, response.getheader)
        return response

    @property
    def cancelled(self) -> bool:
        """Whether the CLI closed the request before it was settled."""
        with self._lock:
            return self._cancelled

    def read_refusal(self) -> bytes:
        """The start of a refused answer's body, as far as it comes in time."""
        data = b""
        deadline = time.monotonic() + REFUSAL_TIMEOUT_S
        with contextlib.suppress(*_STREAM_ERRORS):
            while self._response is not None and len(data) < MAX_REFUSAL_BYTES:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                if self._socket is not None:
                    self._socket.settimeout(left)
                piece = self._response.read1(MAX_REFUSAL_BYTES - len(data))
                if not piece:
                    break
                data += piece
        self.request.received(data)
        return data

    def keep(self) -> None:
        """The answer was whole: keep the connection if it was read to the end first."""
        self.request.end("completed")
        self.wait.end(answered=True)
        if not self._read_to_end():
            return
        with self._lock:
            self._settled.set()
            if self._cancelled:
                return
        if self._socket is not None:
            self._socket.settimeout(CONNECT_TIMEOUT_S)
        self._kept = True
        self._pool.give(self._connection)

    def close(self) -> None:
        """Settle the request; a connection that was not kept is shut down and closed."""
        with self._lock:
            self._settled.set()
        if self._kept:
            return
        if self._response is not None:
            self._response.close()
        shutdown_socket(self._socket)
        self._connection.close()

    def _cancel(self) -> None:
        with self._lock:
            if self._settled.is_set():
                return
            self._cancelled = True
            shutdown_socket(self._socket)

    def _read_to_end(self) -> bool:
        """Read the rest of the answer (after ``[DONE]``, its closing chunk); whether it ended."""
        response = self._response
        if response is None or not self._sent or response.will_close or self._socket is None:
            return False
        if not response.isclosed():
            self._pool.bound_drain(self._cancel)
            try:
                self._socket.settimeout(DRAIN_TIMEOUT_S)
                response.read(MAX_DRAIN_BYTES)
            except (OSError, http.client.HTTPException, ValueError):
                return False
        return response.isclosed() and not response.length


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


class _Server(LoopbackServer):
    """The translator, bound to its one upstream."""

    def __init__(self, sock: socket.socket, binding: Binding) -> None:
        super().__init__(sock, _Handler, _log)
        self.binding = binding
        self.meter = PrefixMeter(mode="translated")
        self.requests = RequestLog(
            mode="translated", emit=lambda line: emit_record(line), flush=flush_records
        )
        self.upstream = _UpstreamPool(binding, ssl.create_default_context())
        self.codex_waits = CodexWaits()
        self.patience = _Patience()
        #: What an answer proved to be needed of each request. A new process asks again.
        self.changes: set[_Change] = set()
        self.answers = KeptAnswers()
        self._answers_lock = threading.Lock()
        self._noted: set[str] = set()

    def keep_answer(self, answer: dict[str, Any]) -> None:
        """Remember what the provider may want back with ``answer``."""
        with self._answers_lock:
            self.answers.keep(answer)

    def note_left_out(self, kinds: frozenset[str]) -> None:
        """Log each unknown kind of entry left out of a history, once: every request has it."""
        for kind in sorted(kinds - self._noted):
            self._noted.add(kind)
            _log(f"left an entry of an unknown kind out of the conversation: {kind}")


def _die_with(parent: int) -> None:
    """Exit when ``parent`` -- the CLI after its exec -- is gone."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
    except (OSError, AttributeError):
        pass  # The poll below still applies.
    if os.getppid() != parent:
        os._exit(0)

    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(1.0)
        os._exit(0)

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


READY_TIMEOUT_S = 10.0
_READY = b"r"


def _serve_child(
    sock: socket.socket,
    make: Callable[[socket.socket], ThreadingHTTPServer],
    parent: int,
    ready: int,
) -> NoReturn:
    """The forked service: detached from the CLI's stdio, gone when it is."""
    try:
        null = os.open(os.devnull, os.O_RDWR)
        os.dup2(null, 0)
        os.dup2(null, 1)
        _die_with(parent)
        server = make(sock)
        os.write(ready, _READY)
        os.close(ready)
        server.serve_forever()
    except BaseException:
        _log("the loopback service stopped")
    finally:
        os._exit(0)


def _start_service(make: Callable[[socket.socket], ThreadingHTTPServer]) -> str:
    """Fork the server ``make`` builds onto a loopback socket; its origin, once it serves.

    Raises OSError when it cannot start or does not report in time.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    read_end, write_end = os.pipe()
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        parent = os.getpid()
        child = os.fork()
        if child == 0:
            os.close(read_end)
            _serve_child(sock, make, parent, write_end)
        os.close(write_end)
        write_end = -1
        readable, _, _ = select.select([read_end], [], [], READY_TIMEOUT_S)
        if not readable or os.read(read_end, 1) != _READY:
            with contextlib.suppress(OSError):
                os.kill(child, signal.SIGKILL)
            with contextlib.suppress(OSError):
                os.waitpid(child, 0)
            raise OSError("the loopback service did not start")
    finally:
        sock.close()
        for end in (read_end, write_end):
            if end >= 0:
                os.close(end)
    return origin


def _exec_cli(argv: list[str], env: dict[str, str], replacements: dict[str, str]) -> NoReturn:
    cli = [_replaced(arg, replacements) for arg in argv]
    cli_env = {name: _replaced(value, replacements) for name, value in env.items()}
    # Only on the CLI's side of the fork: the Python service must see an error, not SIGPIPE.
    for number in _PYTHON_IGNORED:
        signal.signal(number, signal.SIG_DFL)
    os.execvpe(cli[0], cli, cli_env)


def _catalog_path(env: dict[str, str]) -> str:
    """Codex's model catalog, a file in the member's own Codex home."""
    home = env.get("CODEX_HOME") or os.path.join(env.get("HOME", "/"), ".codex")
    path = os.path.join(home, "chat-connection-models.json")
    with contextlib.suppress(OSError, ValueError), open(path, encoding="utf-8") as current:
        if current.read() == CATALOG:
            return path
    os.makedirs(home, exist_ok=True)
    draft = f"{path}.{os.getpid()}"
    with open(draft, "w", encoding="utf-8") as file:
        file.write(CATALOG)
    os.replace(draft, path)
    return path


def _replaced(value: str, replacements: dict[str, str]) -> str:
    for placeholder, actual in replacements.items():
        value = value.replace(placeholder, actual)
    return value


def _launch_passthrough(argv: list[str], env: dict[str, str]) -> NoReturn:
    """A direct plan's member: its CLI behind the meter, or straight at its origin."""
    from cloud_agent_host import model_passthrough

    if any(TOKEN_PLACEHOLDER in value for value in (*argv, *env.values())):
        raise LaunchError("a passthrough has no token to write")
    binding = model_passthrough.PassthroughBinding.from_launch(env)
    marked = f"{ORIGIN_PLACEHOLDER}/{binding.authority}"
    try:
        origin = _start_service(lambda sock: model_passthrough.server(sock, binding))
    except OSError:
        _log("the request meter could not start; the CLI reaches its provider directly")
        _exec_cli(argv, env, {marked: binding.origin})
    _exec_cli(argv, env, {ORIGIN_PLACEHOLDER: origin})


def launch(argv: list[str]) -> NoReturn:
    """Start the service for this member and become its CLI."""
    if not argv:
        raise LaunchError("no CLI to launch")
    env = dict(os.environ)
    if env.get(ENV_CLIENT) == PASSTHROUGH:
        _launch_passthrough(argv, env)
    binding = Binding.from_launch(env, argv)
    try:
        origin = _start_service(lambda sock: _Server(sock, binding))
    except OSError:
        raise LaunchError("the member's loopback service could not start") from None
    replacements = {ORIGIN_PLACEHOLDER: origin, TOKEN_PLACEHOLDER: binding.token}
    if any(CATALOG_PLACEHOLDER in arg for arg in argv):
        replacements[CATALOG_PLACEHOLDER] = _catalog_path(env)
    _exec_cli(argv, env, replacements)


def main(argv: list[str]) -> int:
    """``python3 -I model-protocol-translator.pyz <CLI argv>``."""
    try:
        launch(argv)
    except (LaunchError, OSError) as exc:
        message = str(exc) if isinstance(exc, LaunchError) else "could not start the CLI"
        _log(message)
        return 70

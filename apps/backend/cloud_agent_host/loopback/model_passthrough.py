"""The member's request meter on a direct plan: its CLI's requests, forwarded unchanged.

The CLI speaks its provider's own protocol with its owner's key; the launcher
(:mod:`cloud_agent_host.loopback.protocol_translator`) puts this service in front of it only so
that each model request can be measured (:mod:`cloud_agent_shared.request_prefix`).

The service is bound at launch to one upstream origin, and a request cannot choose
another. Its CLI is told ``http://127.0.0.1:<port>/<authority><path>``, so a CLI that
recognizes its provider from the URL's text still does; only paths under ``/<authority>``
are answered. It holds no key and issues no token: a sibling that reaches the port can do
nothing through it that the public egress does not already allow, except add a record on
this member's stderr, which the platform never acts on.

Requests and answers pass unchanged but for what a hop owns, the provider's errors and
redirects included, since a CLI decides its retries and its compaction from them. The
exceptions are for what a CLI would otherwise give up at or wait for in silence. Claude Code
asks for a shorter answer than the model refused only when it reads that in Anthropic's words,
so it gets it in those. Codex tries again after a 429 only when told when, and waits however
long that is, so it is told of short waits only. pi knows no status from 520 to 524, with
which a proxy says that the provider failed, so it gets a 502 or a 504, and its library waits
however long it is told, so it is asked not to where that is long. A body is measured after it
has been sent, and one the meter cannot read is forwarded all the
same. Each CLI connection keeps its own upstream connection. An answer that ends short of
its declared length closes the CLI's connection at once, so the CLI retries.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import re
import select
import socket
import ssl
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from cloud_agent_host.loopback.loopback_service import (
    CONNECT_TIMEOUT_S,
    IDLE_TIMEOUT_S,
    CodexWaits,
    FinalAnswer,
    LaunchError,
    LoopbackServer,
    PrefixMeter,
    body_pieces,
    closed_while_idle,
    early_answer,
    emit_record,
    flush_records,
    request_key,
    seconds_to_wait,
    watch_client,
)
from cloud_agent_host.loopback.model_request_log import ModelRequest, RequestLog, decoded_start
from cloud_agent_shared.protocol_compat import (
    ANTHROPIC_MESSAGES,
    CHAT_COMPLETIONS,
    ENV_CLIENT,
    ENV_MODEL,
    ENV_TOKEN,
    ENV_UPSTREAM_KEY,
    ENV_UPSTREAM_RELAY,
    ENV_UPSTREAM_URL,
    LAUNCH_ENV,
    PASSTHROUGH,
    RESPONSES,
    passthrough_authority,
    refusals,
    upstream_port,
    upstream_scheme,
)
from cloud_agent_shared.request_prefix import (
    MAX_MEASURED_BODY_BYTES,
    MODEL_CHARS,
    protocol_for_path,
)

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping
    from http.server import ThreadingHTTPServer

    from cloud_agent_shared.model_request import Outcome

MAX_FORWARD_BODY_BYTES = 128 * 1024 * 1024
#: What one read of an answer relays at most.
RELAY_CHUNK_BYTES = 64 * 1024
MAX_CHUNK_LINE_BYTES = 4096
#: What Claude Code takes and the sandbox's Python cannot read: such a refusal is asked for
#: once more without an encoding.
_UNREADABLE = frozenset({"br", "zstd"})
#: As much of a refusal as is read for its reason, before and after it is decompressed.
MAX_REFUSAL_BYTES = 64 * 1024
#: How a proxy says that it did not get the provider's answer (Cloudflare's own statuses),
#: and the common status of the same meaning.
_PROXY_FAILURES = {520: 502, 521: 502, 522: 504, 523: 502, 524: 504}
#: The longest ``Retry-After`` that pi waits out: it shows no wait of its library's.
MAX_PI_WAIT_S = 60
#: A chunk's size: hexadecimal digits alone, without a sign, a prefix or an underscore.
_CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]+")
#: Headers that belong to one hop (RFC 9110 section 7.6.1), or that this hop writes itself.
_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "expect",
    }
)
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})

#: Replaced only by in-process test code, never by a launch variable or a request.
UPSTREAM_CONNECTION: Callable[..., http.client.HTTPConnection] = http.client.HTTPSConnection
#: The host's model relay is the one upstream reached in the clear.
RELAY_CONNECTION: Callable[..., http.client.HTTPConnection] = http.client.HTTPConnection


def _log(category: str) -> None:
    """One line on stderr naming what happened; never a URL, header or body."""
    print(f"model-request-meter: {category}", file=sys.stderr, flush=True)


@dataclass(frozen=True)
class PassthroughBinding:
    """The one upstream origin this member's service forwards to."""

    host: str
    port: int
    #: False only for the host's model relay, reached in the clear.
    tls: bool = True

    @property
    def authority(self) -> str:
        """``host[:port]``, as the CLI's URL names it."""
        return passthrough_authority(self.host, self.port)

    @property
    def origin(self) -> str:
        """The upstream's origin, for a CLI that must reach it without the meter."""
        return f"{'https' if self.tls else 'http'}://{self.authority}"

    @classmethod
    def from_launch(cls, env: MutableMapping[str, str]) -> PassthroughBinding:
        """Take the launch variables out of ``env``: an origin, and nothing secret."""
        values = {name: env.pop(name, "") for name in LAUNCH_ENV}
        if values[ENV_CLIENT] != PASSTHROUGH:
            raise LaunchError("not a passthrough launch")
        if values[ENV_UPSTREAM_KEY] or values[ENV_TOKEN] or values[ENV_MODEL]:
            raise LaunchError("a passthrough holds no key, token or model")
        parts = urlsplit(values[ENV_UPSTREAM_URL])
        scheme = upstream_scheme(values[ENV_UPSTREAM_RELAY], parts.scheme)
        if (
            not scheme
            or not parts.hostname
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
            or parts.username is not None
            or parts.password is not None
        ):
            raise LaunchError(
                "the upstream must be a plain https origin, or the host's model relay"
            )
        return cls(
            host=parts.hostname, port=upstream_port(scheme, parts.port), tls=scheme == "https"
        )

    def upstream_path(self, path: str) -> str | None:
        """The origin's path for a request to ``path``; None outside this binding."""
        prefix = "/" + self.authority
        if not path.startswith(prefix):
            return None
        rest = path[len(prefix) :]
        if rest and rest[0] not in "/?":
            return None
        return rest if rest.startswith("/") else "/" + rest

    def client_location(self, location: str) -> str:
        """A redirect's ``Location`` as the CLI must read it, resolving against loopback."""
        if location.startswith("/") and not location.startswith("//"):
            return "/" + self.authority + location
        return location


class _Refused(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class _ClientGone(Exception):
    """The CLI closed its connection: a cancelled request."""


def _codex_key(body: bytes) -> bytes:
    """What tells a request of Codex apart from its others, the same for each try."""
    try:
        return request_key(json.loads(body))
    except (ValueError, RecursionError, AttributeError, TypeError):
        return hashlib.sha256(body).digest()


def _connection_tokens(value: str | None) -> set[str]:
    """Header names a ``Connection`` header marks as this hop's."""
    return {token.strip().lower() for token in (value or "").split(",") if token.strip()}


def _forwarded(headers: Any) -> list[tuple[str, str]]:
    """Every end-to-end header, in order and with repeats."""
    own = _HOP_HEADERS | _connection_tokens(headers.get("connection"))
    return [(name, value) for name, value in headers.items() if name.lower() not in own]


class _PassthroughHandler(BaseHTTPRequestHandler):
    """One CLI connection: each request forwarded to the origin, its answer relayed."""

    server: _PassthroughServer
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        """Start the connection with no upstream yet."""
        super().setup()
        self._upstream: http.client.HTTPConnection | None = None
        #: The model request being relayed, until its end is recorded.
        self._request: ModelRequest | None = None

    def finish(self) -> None:
        """The CLI's connection is over: so is its upstream one."""
        self._drop_upstream()
        super().finish()

    def log_message(self, *args: Any) -> None:
        """Silence the default access log: request lines carry paths."""
        del args

    def do_GET(self) -> None:
        """Forward the request; every method is forwarded the same way."""
        self._forward()

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_GET

    def _refuse(self, status: int, message: str) -> None:
        data = json.dumps({"error": {"type": "api_error", "message": message}}).encode()
        self.send_response_only(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.send_header("connection", "close")
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(data)
        self.close_connection = True

    def _write(self, data: bytes) -> None:
        try:
            self.wfile.write(data)
            self.wfile.flush()
        except OSError as exc:
            raise _ClientGone from exc

    def _read_body(self) -> bytes:
        if "chunked" in (self.headers.get("transfer-encoding") or "").lower():
            return self._read_chunked()
        declared = self.headers.get("content-length")
        if declared is None:
            return b""
        try:
            length = int(declared)
        except ValueError:
            raise _Refused(400, "The request's Content-Length is not a number.") from None
        if length < 0:
            raise _Refused(400, "The request's Content-Length is not a number.")
        if length > MAX_FORWARD_BODY_BYTES:
            raise _Refused(413, "The request is too large to forward.")
        body = self.rfile.read(length)
        if len(body) != length:
            raise _ClientGone
        return body

    def _read_chunked(self) -> bytes:
        body = bytearray()
        while True:
            line = self.rfile.readline(MAX_CHUNK_LINE_BYTES + 1)
            if not line or len(line) > MAX_CHUNK_LINE_BYTES:
                raise _Refused(400, "The request's chunked body could not be read.")
            digits = line.split(b";", 1)[0].strip()
            if not _CHUNK_SIZE.fullmatch(digits):
                raise _Refused(400, "The request's chunked body could not be read.")
            size = int(digits, 16)
            if size == 0:
                break
            if len(body) + size > MAX_FORWARD_BODY_BYTES:
                raise _Refused(413, "The request is too large to forward.")
            data = self.rfile.read(size + 2)
            if len(data) != size + 2:
                raise _ClientGone
            body += data[:size]
        # Trailers end at an empty line; none is forwarded.
        while (line := self.rfile.readline(MAX_CHUNK_LINE_BYTES + 1)) not in (b"\r\n", b"\n"):
            if not line or len(line) > MAX_CHUNK_LINE_BYTES:
                raise _Refused(400, "The request's chunked body could not be read.")
        return bytes(body)

    def _forward(self) -> None:
        path = self.server.binding.upstream_path(self.path)
        if path is None:
            self._refuse(404, "Not found.")
            return
        try:
            body = self._read_body()
        except _Refused as refused:
            self._refuse(refused.status, refused.message)
            return
        except _ClientGone:
            self.close_connection = True
            return
        done = threading.Event()
        self._readable = False
        self._begin(path, body)
        try:
            connection, early = self._send(path, body, done)
            self._measure(path, body)
            self._answer(path, body, done, connection, early)
        except _Refused as refused:
            self._end("failed")
            self._refuse(refused.status, refused.message)
        except _ClientGone:
            self._end("cancelled")
            _log("the client closed the request")
            self.close_connection = True
            self._drop_upstream()
        finally:
            self._end("failed")
            done.set()

    def _begin(self, path: str, body: bytes) -> None:
        """Follow a request that is about to be sent, if a model answers it."""
        protocol = protocol_for_path(path) if self.command == "POST" else None
        self._request = (
            None
            if protocol is None
            else self.server.requests.begin(protocol, request_bytes=len(body))
        )

    def _end(self, outcome: Outcome) -> None:
        """Record the request's end; a failure after the CLI left is the CLI's doing."""
        if self._request is not None:
            if outcome == "failed" and self._client_left():
                outcome = "cancelled"
            self._request.end(outcome)
            self._request = None

    def _send(
        self, path: str, body: bytes, done: threading.Event
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse | None]:
        """The request, sent upstream; a stale kept connection is replaced once.

        With the connection comes the answer the provider gave before it had taken the whole
        request, if it did. Until ``done``, the CLI's close ends the request.
        """
        for _ in range(2):
            reused = self._upstream is not None
            connection = self._connection()
            try:
                if connection.sock is None:
                    connection.connect()
                else:
                    connection.sock.settimeout(CONNECT_TIMEOUT_S)
                watch_client(self.connection, connection.sock, done)
                self._write_request(connection, path, body)
                return connection, None
            except (OSError, http.client.HTTPException) as exc:
                early = early_answer(connection)
                # A server that closes an idle connection may send a 408 first: that answers
                # no request, and this one goes to a new connection.
                if early is not None and not (reused and early.status == 408):
                    return connection, early
                self._drop_upstream()
                if self._client_left():
                    raise _ClientGone from exc
                # A kept connection that took nothing for so long was not a stale one.
                if not reused or isinstance(exc, TimeoutError):
                    break
        _log("the provider could not be reached")
        raise _Refused(502, "The model provider could not be reached.")

    def _protocol(self, path: str) -> str | None:
        """The protocol a request to the model speaks, or ``None`` for any other request."""
        return protocol_for_path(path) if self.command == "POST" else None

    def _write_request(
        self, connection: http.client.HTTPConnection, path: str, body: bytes
    ) -> None:
        # Codex takes zstd, which would hide why a 429 was given (``_wait_for_codex``).
        plain = self._readable or self._protocol(path) == RESPONSES
        connection.putrequest(self.command, path, skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", self.server.binding.authority)
        for name, value in _forwarded(self.headers):
            if not (plain and name.lower() == "accept-encoding"):
                connection.putheader(name, value)
        if plain:
            connection.putheader("Accept-Encoding", "identity")
        if body or self.command in _BODY_METHODS:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body_pieces(body))

    def _client_left(self) -> bool:
        """Whether the CLI closed its connection: readable with nothing to read."""
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and not self.connection.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True

    def _measure(self, path: str, body: bytes) -> None:
        """Record what a model request sends ahead of the conversation; never fail it."""
        protocol = protocol_for_path(path) if self.command == "POST" else None
        encoding = (self.headers.get("content-encoding") or "identity").strip().lower()
        if (
            protocol is None
            or encoding != "identity"
            or not 0 < len(body) <= MAX_MEASURED_BODY_BYTES
        ):
            return
        try:
            value = json.loads(body)
            model = value.get("model")
            if self._request is not None and isinstance(model, str) and model:
                self._request.model = model[:MODEL_CHARS]
            self.server.meter.report(protocol, value, emit_record)
        except Exception:
            return

    def _connection(self) -> http.client.HTTPConnection:
        if self._upstream is not None and closed_while_idle(self._upstream.sock):
            self._drop_upstream()
        if self._upstream is None:
            binding = self.server.binding
            self._upstream = (
                UPSTREAM_CONNECTION(
                    binding.host, binding.port, timeout=CONNECT_TIMEOUT_S, context=self.server.tls
                )
                if binding.tls
                else RELAY_CONNECTION(binding.host, binding.port, timeout=CONNECT_TIMEOUT_S)
            )
            self._upstream.response_class = FinalAnswer
        return self._upstream

    def _drop_upstream(self) -> None:
        if self._upstream is not None:
            with contextlib.suppress(OSError):
                self._upstream.close()
            self._upstream = None

    def _answer(
        self,
        path: str,
        body: bytes,
        done: threading.Event,
        connection: http.client.HTTPConnection,
        early: http.client.HTTPResponse | None,
    ) -> None:
        response = self._response(connection, early)
        asked = self._limit_refused(path, body, response)
        if asked is not None and self._encoding(response) in _UNREADABLE:
            self._drop_upstream()
            self._readable = True
            model = self._request.model if self._request is not None else None
            self._end("failed")
            self._begin(path, body)
            if self._request is not None:
                self._request.model = model
            connection, early = self._send(path, body, done)
            response = self._response(connection, early)
            asked = self._limit_refused(path, body, response)
        start = b"" if asked is None else self._start_of(response)
        said = decoded_start(start, self._encoding(response), MAX_REFUSAL_BYTES) if start else b""
        if message := refusals.longest_answer(said, asked):
            _log("the model gives no answer this long")
            self._drop_upstream()
            raise _Refused(400, message)
        # The rest of a request answered early was never sent, so nothing can follow it.
        protocol, status = self._protocol(path), response.status
        #: The status and the headers that differ from the provider's; None leaves one out.
        self._told: tuple[int, dict[str, str | None]] = (status, {})
        if protocol == RESPONSES and status == 429:
            start = self._start_of(response)
            self._told = (status, {"retry-after": self._wait_for_codex(body, response, start)})
        elif protocol == RESPONSES and status < 300 and self.server.codex_waits:
            self.server.codex_waits.answered(_codex_key(body))
        elif protocol == CHAT_COMPLETIONS and status >= 400:
            too_long = (seconds_to_wait(response) or 0) > MAX_PI_WAIT_S
            headers: dict[str, str | None] = {"x-should-retry": "false"} if too_long else {}
            self._told = (_PROXY_FAILURES.get(status, status), headers)
        if not self._relay(response, start) or response.will_close or early is not None:
            self._drop_upstream()
        else:
            # Until then its connection takes no further request. ``http.client`` closes an
            # answer by itself only where it has a body, and one of a declared length only
            # since a later Python than the sandbox image has (3.11.2).
            response.close()

    def _response(
        self, connection: http.client.HTTPConnection, early: http.client.HTTPResponse | None
    ) -> http.client.HTTPResponse:
        try:
            if early is None and connection.sock is not None:
                connection.sock.settimeout(IDLE_TIMEOUT_S)
            response = connection.getresponse() if early is None else early
        except (OSError, http.client.HTTPException):
            _log("the provider did not answer")
            self._drop_upstream()
            raise _Refused(502, "The model provider did not answer.") from None
        if self._request is not None:
            self._request.answered(response.status, response.getheader)
        return response

    def _limit_refused(
        self, path: str, body: bytes, response: http.client.HTTPResponse
    ) -> int | None:
        """The ``max_tokens`` of a Messages request, if it may be what the provider refused."""
        if (
            response.status not in refusals.STATUSES
            or self.command != "POST"
            or protocol_for_path(path) != ANTHROPIC_MESSAGES
        ):
            return None
        try:
            asked = json.loads(body)["max_tokens"]
        except (ValueError, RecursionError, LookupError, TypeError):
            return None
        return asked if isinstance(asked, int) else None

    def _wait_for_codex(
        self, body: bytes, response: http.client.HTTPResponse, start: bytes
    ) -> str | None:
        """The ``Retry-After`` of a 429 for Codex; at none its turn fails.

        It waits one out without a word, whatever its length, so it gets none at a used-up
        quota or for longer than ``MAX_CODEX_WAIT_S``.
        """
        if refusals.quota_used_up(start):
            return None
        key = _codex_key(body)
        said = seconds_to_wait(response)
        if said is None and self._encoding(response) not in {"", "identity"}:
            # What cannot be read may be about a quota.
            return None
        wait = self.server.codex_waits.wait(key, said)
        return None if wait is None else str(wait)

    @staticmethod
    def _encoding(response: http.client.HTTPResponse) -> str:
        return (response.getheader("content-encoding") or "").strip().lower()

    def _start_of(self, response: http.client.HTTPResponse) -> bytes:
        """The start of a refusal, which has to be relayed ahead of what is left of it."""
        data = b""
        with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
            while len(data) < MAX_REFUSAL_BYTES:
                piece = response.read1(MAX_REFUSAL_BYTES - len(data))
                if not piece:
                    break
                data += piece
        self._received(data)
        return data

    def _received(self, data: bytes) -> None:
        if self._request is not None:
            self._request.received(data)

    def _relay(self, response: http.client.HTTPResponse, start: bytes) -> bool:
        """Relay ``response`` whole; whether its upstream connection can be used again.

        ``start`` is what was read of its body before. What the CLI is
        told differently is in ``_told``.
        """
        bodiless = self.command == "HEAD" or response.status in {204, 304} or response.status < 200
        unframed = not bodiless and response.length is None
        # An HTTP/1.0 client cannot read a chunked answer: its ends with the connection.
        chunked = unframed and self.request_version != "HTTP/1.0"
        status, headers = self._told
        own = _HOP_HEADERS | _connection_tokens(response.getheader("connection")) | headers.keys()
        changed = status != response.status
        self.send_response_only(status, None if changed else response.reason)
        for name, told in headers.items():
            if told is not None:
                self.send_header(name, told)
        for name, value in response.getheaders():
            if name.lower() == "location":
                self.send_header(name, self.server.binding.client_location(value))
            elif name.lower() not in own:
                self.send_header(name, value)
        declared = response.getheader("content-length")
        if bodiless and declared is not None:
            self.send_header("Content-Length", declared)
        elif chunked:
            self.send_header("Transfer-Encoding", "chunked")
        elif unframed:
            self.send_header("Connection", "close")
        elif not bodiless:
            self.send_header("Content-Length", str(len(start) + (response.length or 0)))
        if bodiless or (response.length == 0 and not start):
            # The head is the whole answer.
            self._end("completed")
        try:
            self.end_headers()
        except OSError as exc:
            raise _ClientGone from exc
        if bodiless:
            return True
        return self._relay_body(response, start, chunked=chunked)

    def _end_if_whole(self, response: http.client.HTTPResponse) -> None:
        """Record the request before the CLI gets what completes its answer.

        Its turn may be over at once, and the record has to be in that turn: either all of a
        declared length has been read, or a stream has said its last word.
        """
        if response.length == 0 or (self._request is not None and self._request.answer_over):
            self._end("completed")

    def _relay_body(
        self, response: http.client.HTTPResponse, start: bytes, *, chunked: bool
    ) -> bool:
        if start:
            self._end_if_whole(response)
            self._write(b"%x\r\n%s\r\n" % (len(start), start) if chunked else start)
        while True:
            try:
                data = response.read1(RELAY_CHUNK_BYTES)
            except (OSError, http.client.HTTPException, ValueError):
                _log("the provider's answer broke off")
                self.close_connection = True
                return False
            if not data:
                break
            self._received(data)
            self._end_if_whole(response)
            self._write(b"%x\r\n%s\r\n" % (len(data), data) if chunked else data)
        if response.length:
            # ``read1`` reports a close before the declared length as an end, not an error.
            _log("the provider's answer broke off")
            self.close_connection = True
            return False
        # Here too before the CLI reads the end. An answer that
        # its connection ends looks whole when the CLI's leaving closed that connection.
        by_length = response.length is not None or response.chunked
        self._end("completed" if by_length or not self._client_left() else "cancelled")
        if chunked:
            self._write(b"0\r\n\r\n")
        return True


class _PassthroughServer(LoopbackServer):
    """The member's loopback service in passthrough, on the socket the launcher bound."""

    def __init__(self, sock: socket.socket, binding: PassthroughBinding) -> None:
        super().__init__(sock, _PassthroughHandler, _log)
        self.codex_waits = CodexWaits()
        self.binding = binding
        self.meter = PrefixMeter(mode="passthrough")
        self.requests = RequestLog(
            mode="passthrough", emit=lambda line: emit_record(line), flush=flush_records
        )
        self.tls = ssl.create_default_context()


def server(sock: socket.socket, binding: PassthroughBinding) -> ThreadingHTTPServer:
    """The service that answers the CLI on ``sock``, ready to serve."""
    return _PassthroughServer(sock, binding)

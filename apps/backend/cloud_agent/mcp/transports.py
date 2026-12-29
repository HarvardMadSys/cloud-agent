"""Carrying MCP over Streamable HTTP, and OAuth metadata over the same guarded client.

The credential goes only to its own origin, a redirect is not followed, and every
message, response, stream and call is bounded.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any

import httpcore
import httpx

from cloud_agent.mcp.http_body import IDENTITY_ENCODING_HEADERS, iter_response_bytes
from cloud_agent.mcp.jsonrpc import (
    MAX_MESSAGE_BYTES,
    MAX_MESSAGE_VALUES,
    MCP_RESERVED_CODES,
    METHOD_NOT_FOUND,
    Incoming,
    JsonRpcError,
    MessageTooLarge,
    UnsupportedProtocolVersion,
    check_values,
    decode,
    encode_error,
    encode_notification,
    encode_request,
    encode_result,
    parsed_message,
)
from cloud_agent.mcp.models import PREFERRED_PROTOCOL_VERSION, AuthKind, AuthProfile
from cloud_agent.mcp.net_policy import (
    EgressPolicy,
    EndpointRejected,
    NormalizedEndpoint,
    UncheckedTarget,
    check_addresses,
    pinned_addresses,
    resolve_checked,
    validate_endpoint,
)
from cloud_agent.mcp.network_failure import network_failure
from cloud_agent.mcp.protocol import (
    CANCELLED,
    INITIALIZE,
    INITIALIZED,
    PING,
    ROOTS_LIST,
    TOOLS_CALL,
    Handshake,
    HandshakeOnly,
    ProtocolError,
    discover_server,
    initialize,
    initialize_params,
    negotiate_version,
    request_headers,
    request_meta,
)
from cloud_agent.mcp.server_words import credentials_of, redirect_refusal, refusal_reason
from cloud_agent.mcp.sse import SseDecoder, SseError, SseEvent, SseTooLarge
from cloud_agent.mcp.tls import shared_tls_context
from cloud_agent.settings import number_setting

PROTOCOL_VERSION_HEADER = "mcp-protocol-version"
SESSION_ID_HEADER = "mcp-session-id"

MAX_RESPONSE_BYTES = 8 * 1024 * 1024
#: For one answer in a sign-in or a token renewal. Those have a few kilobytes; this much lists about
#: 5,000 scopes written as addresses.
MAX_EXCHANGE_BYTES = 256 * 1024
#: Where the ``WWW-Authenticate`` header of a refusal names the resource metadata (RFC 9728).
_RESOURCE_METADATA = re.compile(
    r'\bresource_metadata\s*=\s*(?:"([^"]+)"|([^\s,"]+))', re.IGNORECASE
)
#: The longest that ending one session may take.
SESSION_CLOSE_TIMEOUT_S = 2.0

#: What a server answers to a request in a session it does not know: 404 by the specification, 400
#: by older servers.
_UNKNOWN_SESSION = frozenset({400, 404})
#: The caller, the size of the request and its rate: nothing of these is about the session.
_REFUSED_REQUEST = frozenset({401, 403, 413, 429})
#: The most one tool call may take while its server reports that it is at work. Every CLI waits 26
#: minutes for a tool (``MCP_TOOL_TIMEOUT`` in the runner), and must get the answer before that.
MAX_TOOL_CALL_S = 24 * 60.0
#: Between two requests for the rest of a stream, unless the server names another delay.
_RESUME_DELAY_S = 1.0
_MAX_RESUME_DELAY_S = 30.0
#: How often in a row the rest of a stream may be refused.
_MAX_REFUSED_RESUMES = 3
#: The longest event id sent back in a header. The SDKs' own have under 100 characters.
_MAX_EVENT_ID = 1024
#: The failures of a request before any of it left.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
#: The answers of a proxy that gave up on the server behind it, which may still be at work.
_GATEWAY_GAVE_UP = frozenset({502, 504})

#: A server offering only the 2024-11-05 HTTP+SSE transport answers a POST with 405 or 404.
NOT_STREAMABLE_HTTP = (
    "this address does not accept MCP requests over Streamable HTTP (it answered "
    "{status} to a POST). Connect the server's Streamable HTTP address instead: "
    "a server that offers only the older HTTP+SSE transport (MCP 2024-11-05) is not "
    "supported."
)

#: Most often a site's home page, or a sign-in page in front of the server.
NOT_JSON_REPLY = (
    "this address answered with something other than an MCP server's JSON (a web "
    "page, for example): check that it is the MCP server's address"
)


@dataclass
class _Reads:
    """How many bytes the replies to one discovery may have together, and how many are left."""

    limit: int
    left: int


#: Set in the task of a discovery. The replies to any other call are bounded one by one.
_READS: ContextVar[_Reads | None] = ContextVar("mcp_discovery_reads", default=None)


@contextlib.contextmanager
def reading_at_most(limit: int) -> Iterator[None]:
    """Refuse the replies read inside past ``limit`` bytes together, whatever the server sends."""
    token = _READS.set(_Reads(limit, limit))
    try:
        yield
    finally:
        _READS.reset(token)


async def read_bounded(
    response: httpx.Response, limit: int | None = None, *, is_answer: bool = False
) -> bytes:
    """Read a streamed reply under ``limit`` or :data:`MAX_RESPONSE_BYTES`, then release it.

    ``is_answer`` says that the server took a request and this answers it. Past the limit that is
    a :class:`MessageTooLarge`, so a caller can tell that the request ran.
    """
    try:
        chunks = _bounded_chunks(response, limit, is_answer=is_answer)
        return b"".join([chunk async for chunk in chunks])
    finally:
        await response.aclose()


async def _bounded_chunks(
    response: httpx.Response, limit: int | None = None, *, is_answer: bool
) -> AsyncIterator[bytes]:
    limit = limit or MAX_RESPONSE_BYTES
    total = 0
    reads = _READS.get()
    try:
        async for chunk in iter_response_bytes(response):
            total += len(chunk)
            if total > limit:
                reason = "this server sent more data than the platform will read for one request"
                if is_answer:
                    raise MessageTooLarge(reason)
                raise TransportError(reason, kind="protocol_incompatible")
            if reads is not None:
                reads.left -= len(chunk)
                if reads.left < 0:
                    raise TransportError(
                        f"the server sent more than {reads.limit // (1024 * 1024)} MiB in answer "
                        "to one test; refusing to read on",
                        kind="protocol_incompatible",
                    )
            yield chunk
    except httpx.HTTPError as exc:
        raise ReplyBroken(
            f"the server stopped answering while it was replying: {network_failure(exc)}"
        ) from exc


class TransportError(RuntimeError):
    """Raised when a transport cannot carry a request; ``payload`` is an HTTP error's body.

    ``session_lives`` says that the server has since taken a message in the same session.
    """

    def __init__(
        self,
        message: str,
        *,
        kind: str = "unreachable",
        status: int | None = None,
        payload: bytes = b"",
        session_lives: bool = False,
    ) -> None:
        super().__init__(message)
        self.session_lives = session_lives
        self.kind = kind
        self.status = status
        self.payload = payload

    @property
    def ends_session(self) -> bool:
        """Whether the exchange broke, or the server does not know the session any more."""
        if self.status is None:
            return not self.session_lives
        return self.status in _UNKNOWN_SESSION

    @property
    def leaves_session(self) -> bool:
        """Whether the server's answer says nothing against the session."""
        return self.session_lives or self.status in _REFUSED_REQUEST

    def modern_error(self) -> JsonRpcError | None:
        """The MCP-reserved error in this reply's body, if there is one."""
        try:
            errors = [message.error() for message in decode(self.payload) if message.is_error]
        except JsonRpcError:
            return None
        return next((error for error in errors if error.code in MCP_RESERVED_CODES), None)


class ReplyBroken(TransportError):
    """The connection failed in the middle of a reply."""


class CredentialRefused(TransportError):
    """The server refused the credential of a request; ``for_session`` if perhaps only in its session."""

    def __init__(self, status: int, *, for_session: bool) -> None:
        super().__init__(
            "the server rejected this connection's credential; reconnect it",
            kind="needs_authorization",
            status=status,
        )
        self.for_session = for_session


class SessionEnded(TransportError):
    """The server refused a request, without running it, because it has ended ``session_id``."""

    def __init__(self, session_id: str, method: str) -> None:
        super().__init__(
            f"the server ended this session and did not run {method!r}; try again", status=404
        )
        self.session_id = session_id


@dataclass(frozen=True)
class RemoteTransportConfig:
    """Everything one remote transport needs, with the secret already resolved."""

    endpoint: NormalizedEndpoint
    auth: AuthProfile
    #: Asked before every request, so that an open session follows a changed setting.
    policy: Callable[[], EgressPolicy]
    #: The static credential or OAuth access token, decrypted.
    secret: str | None = None
    protocol_version: str = ""
    session_id: str | None = None


def _http_timeout() -> httpx.Timeout:
    return httpx.Timeout(
        number_setting("mcp_request_timeout_s"), connect=number_setting("mcp_connect_timeout_s")
    )


@contextlib.asynccontextmanager
async def _call_deadline(method: str) -> AsyncIterator[None]:
    """Bound one whole call by the request timeout, which httpx applies to each operation."""
    try:
        async with asyncio.timeout(number_setting("mcp_request_timeout_s")):
            yield
    except TimeoutError as exc:
        raise TransportError(f"the server did not answer {method!r} before the timeout") from exc


class Allowance:
    """What one tool call may take in all, over every request that it makes.

    ``secret_in_force`` reads the credential again, or raises a :class:`TransportError` when the
    right to the server has ended. It is asked before a call goes on after a wait.
    """

    def __init__(self, secret_in_force: Callable[[], Awaitable[str | None]] | None = None) -> None:
        self.secret_in_force = secret_in_force
        self.ends = asyncio.get_running_loop().time() + max(
            MAX_TOOL_CALL_S, number_setting("mcp_request_timeout_s")
        )
        #: For the answer, and as much for what the server reports before it.
        self.bytes_left = 2 * MAX_RESPONSE_BYTES


class _Call:
    """One request to a server: its time, and what is known of the server's work on it."""

    def __init__(self, method: str, allowance: Allowance | None) -> None:
        self.method = method
        self.allowance = allowance or Allowance()
        self.request_id = ""
        #: The session the request was sent in, and with what secret.
        self.session_id: str | None = None
        self.secret: str | None = None
        #: Whether the server may still be at work on it: it was sent, and not answered or refused.
        self.running = False
        #: Where the answer's stream can be taken up again: the last event the server numbered.
        self.event_id = ""
        self.resume_delay_s = _RESUME_DELAY_S
        self._silence_s = number_setting("mcp_request_timeout_s")
        now = asyncio.get_running_loop().time()
        if method != TOOLS_CALL:
            self.allowance.ends = now + self._silence_s
            self.allowance.bytes_left = MAX_RESPONSE_BYTES
        #: Ends a request whose server is silent for the request timeout, whatever keeps the
        #: connection open, and a tool call after :data:`MAX_TOOL_CALL_S` in any case.
        self.limit = asyncio.timeout(self._until_silence(now))

    def _until_silence(self, now: float) -> float:
        return min(self._silence_s, self.allowance.ends - now)

    async def trace(self, name: str, _info: Mapping[str, Any]) -> None:
        """Follow the HTTP client: nothing is sent while it opens a new connection."""
        if name.endswith("connect_tcp.started"):
            self.running = False
        elif name.endswith("send_request_headers.started"):
            self.running = True

    def heard(self, event: SseEvent, messages: list[Incoming]) -> None:
        """Remember where the stream is, and wait on for a server that reports its work.

        A ping says only that the server is there.
        """
        if event.id:
            sendable = event.id.isascii() and event.id.isprintable()
            self.event_id = event.id if sendable and len(event.id) <= _MAX_EVENT_ID else ""
        if event.retry is not None:
            self.resume_delay_s = min(max(event.retry / 1000, _RESUME_DELAY_S), _MAX_RESUME_DELAY_S)
        if any(message.method != PING for message in messages):
            now = asyncio.get_running_loop().time()
            self.limit.reschedule(now + self._until_silence(now))

    def overdue(self) -> str:
        """Why :attr:`limit` ended the call."""
        if self.method == TOOLS_CALL and asyncio.get_running_loop().time() >= self.allowance.ends:
            return f"the server was still running this tool after {MAX_TOOL_CALL_S / 60:g} minutes"
        return f"the server did not answer {self.method!r} before the timeout"

    def failure(self, exc: TransportError, *, session_lives: bool) -> TransportError:
        """``exc``, with what an agent has to know before it calls the tool again."""
        if self.method != TOOLS_CALL:
            return exc
        return TransportError(
            f"{exc}. The tool may have run: check before calling it again.",
            kind=exc.kind,
            status=exc.status,
            payload=exc.payload,
            session_lives=session_lives,
        )


def _auth_headers(config: RemoteTransportConfig) -> dict[str, str]:
    if config.auth.kind is AuthKind.NONE or not config.secret:
        return {}
    if config.auth.kind is AuthKind.STATIC:
        try:
            return config.auth.header.render(config.secret)
        except EndpointRejected as exc:
            raise TransportError(str(exc), kind="blocked_target") from exc
    return {"Authorization": f"Bearer {config.secret}"}


def merge_headers(base: dict[str, str], extra: Mapping[str, str]) -> dict[str, str]:
    """Overlay ``extra`` on ``base``, whatever the case of the names."""
    replaced = {name.lower() for name in extra}
    return {key: value for key, value in base.items() if key.lower() not in replaced} | dict(extra)


def build_headers(config: RemoteTransportConfig, *, body: bool) -> dict[str, str]:
    """Assemble the header set for one outbound request, the credential last."""
    headers: dict[str, str] = {
        "accept": "application/json, text/event-stream",
        **IDENTITY_ENCODING_HEADERS,
    }
    if body:
        headers["content-type"] = "application/json"
    if config.protocol_version:
        headers[PROTOCOL_VERSION_HEADER] = config.protocol_version
    if config.session_id:
        headers[SESSION_ID_HEADER] = config.session_id
    return merge_headers(headers, _auth_headers(config))


@dataclass
class _Dialled:
    """Where the connections of one HTTP client may lead, and the policy that last allowed it."""

    allowed_by: EgressPolicy | None = None
    addresses: set[str] = field(default_factory=set)


class StreamableHttpTransport:
    """One MCP connection over Streamable HTTP; :func:`connect_streamable` opens its session."""

    def __init__(
        self,
        config: RemoteTransportConfig,
        client: httpx.AsyncClient,
        *,
        owns_client: bool = False,
    ) -> None:
        #: Its session id and protocol version follow what the server assigns.
        self._config = config
        self._client = client
        self._owns_client = owns_client
        self._next_id = 0
        #: Set once :meth:`terminate` starts: no request leaves after that.
        self._closed = False
        #: Shared, as the client is, with the transport that agrees a new session.
        self._dialled = _Dialled()
        #: Set once the policy has come to refuse the server, which ends the calls that still run.
        self._refused = False
        #: Held while a new session replaces one the server ended.
        self._replacing = asyncio.Lock()
        #: A renewed secret that the server has not yet taken in the session it did not open.
        self._untried: str | None = None
        #: Whether each request carries its version and capabilities (the
        #: 2026-07-28 shape), rather than an ``initialize`` handshake.
        self.stateless = True

    async def aclose(self) -> None:
        """Release the HTTP pool only when this transport created it."""
        if self._owns_client:
            await self._client.aclose()

    @property
    def session_id(self) -> str | None:
        """The session the server assigned, if any."""
        return self._config.session_id

    @property
    def protocol_version(self) -> str:
        """The revision in force for this connection."""
        return self._config.protocol_version

    def set_protocol_version(self, version: str) -> None:
        """Record the revision the handshake or discovery agreed to."""
        self._config = replace(self._config, protocol_version=version)

    def renew_secret(self, secret: str | None) -> None:
        """Send the next requests with ``secret``, in the same session."""
        self._config = replace(self._config, secret=secret)
        self._untried = secret if self.session_id else None

    def _capture(self, response: httpx.Response) -> None:
        """Take the session and revision a reply names, unless a newer session is in force."""
        if response.request.headers.get(SESSION_ID_HEADER) != self._config.session_id:
            return
        self._config = replace(
            self._config,
            session_id=response.headers.get(SESSION_ID_HEADER) or self._config.session_id,
            protocol_version=response.headers.get(PROTOCOL_VERSION_HEADER)
            or self._config.protocol_version,
        )

    async def _guard(self) -> None:
        """Check the endpoint and the addresses it resolves to before dialling it."""
        endpoint, policy, dialled = self._config.endpoint, self._config.policy(), self._dialled
        if dialled.addresses and policy != dialled.allowed_by:
            # A connection the client keeps open stays at its address when the name moves to another.
            try:
                check_addresses(endpoint.host, dialled.addresses, policy)
            except EndpointRejected as exc:
                raise TransportError(str(exc), kind=exc.kind) from exc
        await guard_target(endpoint.url, policy, origin=endpoint.origin)
        if policy != self._config.policy():
            # It changed during the lookup.
            return await self._guard()
        dialled.allowed_by = policy
        dialled.addresses.update(pinned_addresses(endpoint.host))

    async def refused_by_policy(self) -> bool:
        """Whether the policy has changed since it allowed the server's address, and refuses it now.

        A failed lookup says nothing about the policy.
        """
        self._refused = False
        if self._dialled.allowed_by in (None, self._config.policy()):
            return False
        try:
            await self._guard()
        except TransportError as exc:
            self._refused = exc.kind == "blocked_target"
        return self._refused

    async def _drain_sse(
        self,
        response: httpx.Response,
        *,
        expect_key: str,
        poster: Callable[[bytes], Awaitable[httpx.Response]],
        limit: int = MAX_MESSAGE_BYTES,
        call: _Call | None = None,
    ) -> Incoming | None:
        """Read an SSE reply up to the response for ``expect_key``, if one arrives.

        No event may be larger than ``limit``.

        Reading stops there: a server that held the stream open afterwards would
        otherwise hold this call, its socket and its session. The caller closes
        the response.
        """
        decoder = SseDecoder(max_event_bytes=limit)
        try:
            # Too much on the stream says nothing about the answer, which may still come.
            left = MAX_RESPONSE_BYTES if call is None else max(1, call.allowance.bytes_left)
            async for chunk in _bounded_chunks(response, left, is_answer=False):
                if call is not None:
                    call.allowance.bytes_left -= len(chunk)
                for event in decoder.feed(chunk):
                    for message in _messages(event, call):
                        if message.is_response:
                            if message.key == expect_key:
                                return message
                        elif message.is_request and not self.stateless:
                            # A stateless-era server may send no request of its own.
                            await read_bounded(await poster(_answer(message)))
            for event in decoder.close():
                for message in _messages(event, call):
                    if message.is_response and message.key == expect_key:
                        return message
        except SseTooLarge as exc:
            raise MessageTooLarge("the server sent an oversized SSE event") from exc
        except SseError as exc:
            raise TransportError(
                "the server sent an invalid SSE event", kind="protocol_incompatible"
            ) from exc
        return None

    async def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        input_schema: Mapping[str, Any] | None = None,
        allowance: Allowance | None = None,
    ) -> Any:
        """Send one request and return its result, within the call's limits.

        One the server refused because it had ended the session is sent once more, in a new one.
        One that is given up while the server may be at work on it is cancelled there.
        ``allowance`` is shared by the requests of one tool call.
        """
        call = _Call(method, allowance)
        try:
            try:
                async with call.limit:
                    try:
                        return await self._exchange(call, params, input_schema)
                    except TransportError as exc:
                        session_id = self._refused_session(call, exc)
                        if session_id is None:
                            raise
                        await self._replace_session(session_id)
                    return await self._exchange(call, params, input_schema)
            except TimeoutError as exc:
                raise TransportError(call.overdue()) from exc
            except TransportError as exc:
                if not (self._refused and self._closed):
                    raise
                raise TransportError(
                    "an administrator no longer allows connections to this server's address",
                    kind="blocked_target",
                ) from exc
        except BaseException as exc:
            if not call.running:
                raise
            told = await self._cancel(call)
            if isinstance(exc, TransportError):
                # A broken reply may be the end of the session; a slow tool is not.
                lives = told and call.limit.expired()
                raise call.failure(exc, session_lives=lives) from exc
            raise

    async def _cancel(self, call: _Call) -> bool:
        """Tell the server to stop work that nobody waits for, also when the caller has gone.

        Whether it took that, which a server does only in a session it knows.

        A stateless server is told by the end of the stream, and ``initialize`` may not be
        cancelled.
        """
        if self.stateless or call.method == INITIALIZE:
            return False

        async def tell() -> bool:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(SESSION_CLOSE_TIMEOUT_S):
                    if self._config.session_id != call.session_id:
                        return False
                    params = {"requestId": call.request_id, "reason": "the caller stopped waiting"}
                    payload = encode_notification(CANCELLED, params)
                    response = await self._post(payload, method=CANCELLED, params=params)
                    await read_bounded(response)
                    return response.is_success
            return False

        telling = asyncio.create_task(tell())
        try:
            return await asyncio.shield(telling)
        except asyncio.CancelledError:
            await asyncio.shield(telling)
            raise

    def _refused_session(self, call: _Call, exc: TransportError) -> str | None:
        """The session to replace before ``call`` is sent again, or None if ``exc`` is final.

        A server may tie a session to the token that opened it, and refuse a renewed one there.
        One that does so with a 400 or a 404 is dealt with as one that has ended the session.
        """
        if isinstance(exc, SessionEnded):
            return exc.session_id
        if not isinstance(exc, CredentialRefused) or not exc.for_session:
            return None
        untried = self._untried is not None and call.secret == self._untried
        # Another call may have had the session replaced meanwhile.
        return call.session_id if untried or call.session_id != self.session_id else None

    async def _replace_session(self, ended: str) -> None:
        """Agree a new session in place of ``ended``, unless a concurrent call already has.

        A transport of its own agrees it, so that no other request leaves without a session.
        """
        async with self._replacing:
            if self._closed or self._config.session_id != ended:
                return
            fresh = StreamableHttpTransport(
                replace(self._config, session_id=None, protocol_version=""), self._client
            )
            fresh.stateless = False
            fresh._dialled = self._dialled
            try:
                await _handshake(fresh)
            except (JsonRpcError, ProtocolError) as exc:
                raise TransportError(
                    f"the server ended this session and refused a new one: {exc}",
                    kind="protocol_incompatible",
                ) from exc
            # The secret may have been renewed meanwhile.
            self._config = replace(fresh._config, secret=self._config.secret)
            self._untried = None

    async def _exchange(
        self,
        call: _Call,
        params: Mapping[str, Any] | None,
        input_schema: Mapping[str, Any] | None,
    ) -> Any:
        method = call.method
        self._next_id += 1
        request_id = call.request_id = f"c{self._next_id}"
        meta = request_meta(self.protocol_version) if self.stateless else {}
        if method == TOOLS_CALL:
            # Without it a server reports no progress.
            meta["progressToken"] = request_id
        if meta:
            params = {**(params or {}), "_meta": meta}
        body = encode_request(request_id, method, params)

        async def post(payload: bytes, call: _Call | None = None) -> httpx.Response:
            return await self._post(
                payload, method=method, params=params, input_schema=input_schema, call=call
            )

        # A result may be large for its pictures, which are made smaller (``mcp.pictures``).
        limit = MAX_RESPONSE_BYTES if method == TOOLS_CALL else MAX_MESSAGE_BYTES
        response = await post(body, call)
        try:
            call.running = response.is_success or response.status_code in _GATEWAY_GAVE_UP
            await self._raise_for_status(response, method, request_id=request_id)
            self._capture(response)
            call.session_id = response.headers.get(SESSION_ID_HEADER) or call.session_id
            if call.secret == self._untried:
                self._untried = None
            content_type = response.headers.get("content-type", "")
            if content_type.startswith("text/event-stream"):
                answer = await self._streamed_answer(response, call=call, limit=limit, poster=post)
                return answer.result()
            payload = await read_bounded(response, is_answer=True)
            call.running = False
            if response.status_code == 202:
                # Accepted, with no body.
                return None
            try:
                messages = decode(payload, limit=limit)
            except JsonRpcError as exc:
                # The parser's own words stay in the traceback.
                cause = exc.__cause__
                if not isinstance(cause, ValueError):
                    raise
                raise TransportError(NOT_JSON_REPLY, kind="protocol_incompatible") from cause
            for message in messages:
                if message.is_response and message.key == request_id:
                    return message.result()
            raise TransportError(
                f"the server's reply to {method!r} did not carry that request's id",
                kind="protocol_incompatible",
            )
        except MessageTooLarge:
            call.running = False
            raise
        finally:
            await response.aclose()

    async def _streamed_answer(
        self,
        response: httpx.Response,
        *,
        call: _Call,
        limit: int,
        poster: Callable[[bytes], Awaitable[httpx.Response]],
    ) -> Incoming:
        """Read the answer from its stream, and from the streams that go on with it.

        A server may close a stream whose events it numbers and work on, to save the connection,
        and a connection may fail. The rest of the stream is then asked for.
        """
        while True:
            try:
                answer = await self._drain_sse(
                    response, expect_key=call.request_id, limit=limit, poster=poster, call=call
                )
                if answer is not None:
                    call.running = False
                    return answer
                ended = TransportError(
                    f"the server did not answer {call.method!r} on the stream it opened",
                    kind="protocol_incompatible",
                )
            except ReplyBroken as exc:
                ended = exc
            finally:
                await response.aclose()
            if self.stateless or not call.event_id:
                raise ended
            response = await self._rest_of_stream(call, ended)

    async def _rest_of_stream(self, call: _Call, ended: TransportError) -> httpx.Response:
        """Open the stream that goes on after the last event of ``call``, or raise ``ended``.

        A refusal here never sends the request again: the server has run it.
        """
        secret_in_force = call.allowance.secret_in_force
        for _ in range(_MAX_REFUSED_RESUMES):
            await asyncio.sleep(call.resume_delay_s)
            secret = self._config.secret if secret_in_force is None else await secret_in_force()
            if self._closed or self._config.session_id != call.session_id:
                break
            try:
                await self._guard()
                config = replace(self._config, secret=secret)
                headers = {
                    "accept": "text/event-stream",
                    "last-event-id": call.event_id,
                }
                request = self._client.build_request(
                    "GET",
                    config.endpoint.url,
                    headers=merge_headers(build_headers(config, body=False), headers),
                    timeout=_http_timeout(),
                )
                response = await self._client.send(request, stream=True)
            except (httpx.HTTPError, TransportError) as exc:
                if isinstance(exc, TransportError) and exc.kind == "blocked_target":
                    raise
                continue
            if response.status_code == 200 and response.headers.get("content-type", "").startswith(
                "text/event-stream"
            ):
                return response
            await response.aclose()
            if response.status_code < 500 and response.status_code not in (409, 429):
                break
        raise ended

    async def notify(self, method: str) -> None:
        """Send one notification, which expects no reply."""
        async with _call_deadline(method):
            response = await self._post(encode_notification(method), method=method, params=None)
            try:
                await self._raise_for_status(response, method)
                self._capture(response)
                await read_bounded(response)
            finally:
                await response.aclose()

    async def _post(
        self,
        payload: bytes,
        *,
        method: str,
        params: Mapping[str, Any] | None,
        input_schema: Mapping[str, Any] | None = None,
        call: _Call | None = None,
    ) -> httpx.Response:
        await self._guard()
        if self._closed:
            raise TransportError("the connection to this server was closed")
        config = self._config
        headers = build_headers(config, body=True)
        if self.stateless:
            headers = merge_headers(
                headers, request_headers(method, params, input_schema=input_schema)
            )
        request = self._client.build_request(
            "POST",
            config.endpoint.url,
            content=payload,
            headers=headers,
            timeout=_http_timeout(),
            extensions={} if call is None else {"trace": call.trace},
        )
        if call is not None:
            call.running, call.session_id = True, config.session_id
            call.secret = config.secret
        try:
            # Streamed: read_bounded bounds the body, and a server may hold it open for an answer to
            # its own request.
            return await self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            if call is not None and isinstance(exc, _NOT_SENT):
                call.running = False
            raise TransportError(
                f"the server could not be reached: {network_failure(exc)}"
            ) from exc

    async def _raise_for_status(
        self, response: httpx.Response, method: str, *, request_id: str = ""
    ) -> None:
        """Turn an HTTP failure into a diagnosis."""
        if response.status_code in (401, 403):
            in_session = not self.stateless and SESSION_ID_HEADER in response.request.headers
            raise CredentialRefused(
                response.status_code,
                for_session=in_session
                and (response.status_code == 401 or await _is_about_session(response)),
            )
        session_id = None if self.stateless else response.request.headers.get(SESSION_ID_HEADER)
        if response.status_code == 404 and session_id:
            # The specification has a server answer 404 to every request in a session it has ended.
            payload = await _possible_answer(response, request_id) if request_id else None
            if payload is not None:
                raise TransportError(self._refusal(response, method, payload), status=404)
            raise SessionEnded(session_id, method)
        if response.status_code == 404:
            raise TransportError(
                f"the server has no MCP endpoint at that address ({method})", status=404
            )
        if response.is_redirect:
            raise TransportError(
                redirect_refusal(response, self._credentials(response.request)),
                kind="protocol_incompatible",
                status=response.status_code,
            )
        if response.status_code >= 400:
            payload = await read_bounded(response)
            raise TransportError(
                self._refusal(response, method, payload),
                kind="protocol_incompatible",
                status=response.status_code,
                payload=payload,
            )

    def _credentials(self, request: httpx.Request) -> set[str]:
        return credentials_of(request, _auth_headers(self._config).keys(), self._config.secret)

    def _refusal(self, response: httpx.Response, method: str, payload: bytes) -> str:
        """Name the status, with the reason the server gives, so that an agent can correct it."""
        answered = f"the server answered {response.status_code} to {method!r}"
        reason = refusal_reason(payload, self._credentials(response.request))
        return f'{answered} and said: "{reason}"' if reason else answered

    async def terminate(self) -> None:
        """End the session, when the server issued one, checking the dial in this task.

        A replacement already being agreed is waited for, and it is the session that ends.
        """
        self._closed = True
        async with self._replacing:
            config = self._config
            if not config.session_id or self.stateless:
                return
            try:
                await self._guard()
                request = self._client.build_request(
                    "DELETE",
                    config.endpoint.url,
                    headers=build_headers(config, body=False),
                    timeout=_http_timeout(),
                )
                await read_bounded(await self._client.send(request, stream=True))
            except (httpx.HTTPError, TransportError):
                # Best effort: the session may already have timed out upstream.
                return
            finally:
                self._config = replace(self._config, session_id=None)


def _messages(event: SseEvent, call: _Call | None) -> list[Incoming]:
    """The JSON-RPC messages one SSE event carries, noted in ``call``; the rest is skipped."""
    messages: list[Incoming] = []
    if event.data:
        check_values(event.data)
        with contextlib.suppress(SseError):
            payload = event.json()
            items = payload if isinstance(payload, list) else [payload]
            messages = [parsed_message(item) for item in items if isinstance(item, Mapping)]
    if call is not None:
        call.heard(event, messages)
    return messages


def _answer(message: Incoming) -> bytes:
    """Answer a server's own request: a ping, no roots, and a refusal for anything else."""
    if message.method == PING:
        return encode_result(message.raw_id, {})
    if message.method == ROOTS_LIST:
        return encode_result(message.raw_id, {"roots": []})
    return encode_error(
        message.raw_id,
        JsonRpcError(METHOD_NOT_FOUND, f"this platform does not handle {message.method!r}"),
    )


async def _is_about_session(response: httpx.Response) -> bool:
    """Whether a 403 speaks of the session, rather than of a permission the token lacks.

    One that gives no reason is taken to be about a permission: a new session would not help, and
    what the server keeps in the present one would be lost.
    """
    if "insufficient_scope" in response.headers.get("www-authenticate", ""):
        return False
    with contextlib.suppress(TransportError):
        return b"session" in (await read_bounded(response, MAX_EXCHANGE_BYTES)).lower()
    return False


async def _possible_answer(response: httpx.Response, request_id: str) -> bytes | None:
    """The body of an HTTP error that may be the reply to one request, or None.

    The server may have run such a request.
    The refusal of an ended session opens no stream, and its body names no request.
    """
    if response.headers.get("content-type", "").lower().startswith("text/event-stream"):
        return b""
    payload = await read_bounded(response)
    return payload if json.dumps(request_id).encode() in payload else None


async def guard_target(
    url: str,
    policy: EgressPolicy,
    *,
    origin: str | None = None,
) -> NormalizedEndpoint:
    """Validate a URL and every address it resolves to before anything dials it.

    ``origin`` binds the target to the one the credential belongs to.
    """
    try:
        endpoint = validate_endpoint(url, policy)
    except EndpointRejected as exc:
        raise TransportError(str(exc), kind=exc.kind) from exc
    if origin is not None and endpoint.origin != origin:
        raise TransportError(
            f"{endpoint.origin} is not the origin this connection's credential belongs to",
            kind="blocked_target",
        )
    await _resolve_or_refuse(endpoint, policy)
    return endpoint


async def _resolve_or_refuse(endpoint: NormalizedEndpoint, policy: EgressPolicy) -> None:
    try:
        await resolve_checked(endpoint, policy)
    except EndpointRejected as exc:
        raise TransportError(str(exc), kind=exc.kind) from exc
    except OSError as exc:
        raise TransportError(
            f"{endpoint.host} could not be resolved: {network_failure(exc)}"
        ) from exc


def build_client() -> httpx.AsyncClient:
    """Build the HTTP client a transport dials with."""
    return pinned_client(_http_timeout())


def pinned_client(timeout: httpx.Timeout) -> httpx.AsyncClient:
    """An HTTP client that dials only checked addresses.

    It follows no redirect: one would re-send the credential to whatever host
    the response names.
    """
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        headers=IDENTITY_ENCODING_HEADERS,
        transport=pinned_transport(verify=shared_tls_context()),
    )


@dataclass(frozen=True)
class Reply:
    """One answer from :func:`exchange`: its status and its bounded body."""

    status: int
    payload: bytes
    headers: httpx.Headers = field(default_factory=httpx.Headers, compare=False)

    def document(self) -> Mapping[str, Any]:
        """The body as a JSON object; an empty body reads as ``{}``.

        Raises :class:`ValueError` whose message completes "the answer ...": it
        ``is not JSON``, ``is not a JSON object`` or holds too many values. Nesting too
        deep to parse is not JSON either.
        """
        try:
            text = self.payload.decode("utf-8-sig")
            check_values(text)
            document = json.loads(text or "{}")
        except MessageTooLarge as exc:
            raise ValueError(f"holds more than {MAX_MESSAGE_VALUES:,} JSON values") from exc
        except (ValueError, RecursionError) as exc:
            raise ValueError("is not JSON") from exc
        if not isinstance(document, Mapping):
            raise ValueError("is not a JSON object")
        return document


async def exchange(
    endpoint: NormalizedEndpoint,
    method: str,
    *,
    timeout: httpx.Timeout,
    headers: Mapping[str, str],
    json_body: Mapping[str, Any] | None = None,
    form: Mapping[str, str] | None = None,
    read_refusal: bool = True,
    client: httpx.AsyncClient | None = None,
) -> Reply:
    """Send one request to a checked endpoint and read its answer under :data:`MAX_EXCHANGE_BYTES`.

    ``endpoint`` must have passed the egress check: the pinned client dials only the
    addresses that check pinned, and follows no redirect. With ``read_refusal`` false a
    4xx or 5xx answer comes back without its body, unread. A failure to send or to
    read is the caller's to word, so it propagates: :class:`httpx.HTTPError` from
    sending, and :class:`TransportError` from a body cut off or over the cap.

    httpx applies ``timeout.read`` to each read, so the whole exchange is bounded too, by the
    connect and read timeouts together: past them, :class:`httpx.ReadTimeout`. A connection
    never made still ends as the :class:`httpx.ConnectTimeout` that says nothing was sent.
    """
    assert timeout.connect is not None and timeout.read is not None
    http = client or pinned_client(timeout)
    try:
        request = http.build_request(
            method,
            endpoint.url,
            json=None if json_body is None else dict(json_body),
            data=form,
            headers=headers,
            timeout=timeout,
        )
        async with asyncio.timeout(timeout.connect + timeout.read):
            response = await http.send(request, stream=True)
            if not read_refusal and response.status_code >= 400:
                await response.aclose()
                return Reply(response.status_code, b"", response.headers)
            payload = await read_bounded(response, MAX_EXCHANGE_BYTES)
            return Reply(response.status_code, payload, response.headers)
    except TimeoutError as exc:
        raise httpx.ReadTimeout("the exchange passed its deadline", request=request) from exc
    finally:
        if client is None:
            await http.aclose()


def pinned_transport(**kwargs: Any) -> httpx.AsyncHTTPTransport:
    """An HTTP transport whose pool dials the address the policy checked.

    Without it the dial is a second lookup, which a rebinding name answers
    differently. TLS still verifies the original host name.
    """
    return transport_dialling_with(_PinnedNetworkBackend, **kwargs)


def transport_dialling_with(
    dialler: type[DelegatingNetworkBackend], **kwargs: Any
) -> httpx.AsyncHTTPTransport:
    """An HTTP transport whose pool opens its connections through ``dialler``.

    httpx has no hook for its pool's network backend, so it is replaced, and
    missing internals raise. An explicit transport also ignores ``HTTP_PROXY``, a
    destination nothing validated.
    """
    transport = httpx.AsyncHTTPTransport(**kwargs)
    pool = getattr(transport, "_pool", None)
    backend = getattr(pool, "_network_backend", None)
    if pool is None or backend is None:
        raise RuntimeError("httpx no longer exposes the connection pool this address check needs")
    pool._network_backend = dialler(backend)
    return transport


class DelegatingNetworkBackend(httpcore.AsyncNetworkBackend):
    """A pool's own network backend, for a subclass to check what it dials."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Dial as the wrapped backend does."""
        return await self._inner.connect_tcp(
            host,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Open a unix socket; nothing here resolves, so nothing is checked."""
        return await self._inner.connect_unix_socket(
            path, timeout=timeout, socket_options=socket_options
        )

    async def sleep(self, seconds: float) -> None:
        """Delegate a retry backoff to the wrapped backend."""
        await self._inner.sleep(seconds)


class _PinnedNetworkBackend(DelegatingNetworkBackend):
    """Dial a checked name at its checked addresses, and refuse any other."""

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Try each validated address in the resolver's order, within one connect budget."""
        pinned = pinned_addresses(host)
        if not pinned:
            raise UncheckedTarget(
                f"{host} was not checked before it was dialled, so it will not be dialled"
            )
        deadline = None if timeout is None else time.monotonic() + timeout
        failure: Exception | None = None
        for address in pinned:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                break
            try:
                return await self._inner.connect_tcp(
                    address,
                    port,
                    timeout=remaining,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except Exception as exc:
                failure = exc
        if failure is None:
            raise UncheckedTarget(f"{host} could not be reached within its connect budget")
        raise failure


async def _discover_modern(transport: StreamableHttpTransport) -> Handshake:
    try:
        return await discover_server(transport)
    except (UnsupportedProtocolVersion, TransportError) as exc:
        # Over HTTP the refusal may instead be the body of a 400.
        error = exc.modern_error() if isinstance(exc, TransportError) else exc
        if not isinstance(error, UnsupportedProtocolVersion) or not error.supported:
            raise
        transport.set_protocol_version(negotiate_version(error.supported))
        return await discover_server(transport)


async def connect_streamable(
    config: RemoteTransportConfig,
    *,
    client: httpx.AsyncClient | None = None,
) -> tuple[StreamableHttpTransport, Handshake]:
    """Open an HTTP connection, detecting which protocol era the server speaks."""
    transport = StreamableHttpTransport(
        config, client or build_client(), owns_client=client is None
    )
    try:
        return transport, await _agree(transport)
    except BaseException:
        await transport.aclose()
        raise


async def _agree(transport: StreamableHttpTransport) -> Handshake:
    """Try the stateless revision first, then the handshake.

    An MCP-reserved error, whatever status carried it, is a stateless-era
    server refusing this request, so it is final, unless it names only
    revisions that open with the handshake. Any other refusal, a plain
    ``method not found`` included, is a server that predates that shape. An
    address that refuses both POSTs with 404 or 405 is what a server offering
    only the 2024-11-05 HTTP+SSE transport answers.
    """
    transport.set_protocol_version(PREFERRED_PROTOCOL_VERSION)
    refused_status: int | None = None
    try:
        handshake = await _discover_modern(transport)
        transport.set_protocol_version(handshake.protocol_version)
        return handshake
    except TransportError as exc:
        if exc.modern_error() is not None:
            raise
        refused_status = exc.status
    except JsonRpcError as exc:
        if exc.code in MCP_RESERVED_CODES:
            raise
    except HandshakeOnly:
        pass

    transport.stateless = False
    transport.set_protocol_version("")
    try:
        return await _handshake(transport)
    except TransportError as exc:
        if exc.status in (404, 405) and refused_status in (404, 405):
            raise TransportError(
                NOT_STREAMABLE_HTTP.format(status=exc.status), kind=exc.kind, status=exc.status
            ) from exc
        raise


async def _handshake(transport: StreamableHttpTransport) -> Handshake:
    """Agree a revision through ``initialize``, then tell the server we are ready.

    A session the server opened is ended when that does not finish: nothing will use it.
    """
    try:
        handshake = await initialize(transport)
        transport.set_protocol_version(handshake.protocol_version)
        await transport.notify(INITIALIZED)
    except BaseException:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(SESSION_CLOSE_TIMEOUT_S):
                await transport.terminate()
        raise
    return handshake


async def fetch_metadata(
    url: str, *, policy: EgressPolicy, client: httpx.AsyncClient | None = None
) -> Mapping[str, Any]:
    """Fetch one OAuth metadata document under the policy and pinning MCP traffic gets."""
    endpoint = await guard_target(url, policy)
    try:
        reply = await exchange(
            endpoint,
            "GET",
            timeout=httpx.Timeout(number_setting("mcp_metadata_timeout_s")),
            headers={"accept": "application/json", **IDENTITY_ENCODING_HEADERS},
            read_refusal=False,
            client=client,
        )
    except httpx.HTTPError as exc:
        raise TransportError(
            f"{endpoint.origin} could not be reached: {network_failure(exc)}"
        ) from exc
    if reply.status >= 400:
        raise TransportError(
            f"{endpoint.origin} answered {reply.status} for its metadata", status=reply.status
        )
    try:
        return reply.document()
    except ValueError as exc:
        raise TransportError(f"that metadata document {exc}") from exc


async def named_resource_metadata(
    url: str, *, policy: EgressPolicy, client: httpx.AsyncClient | None = None
) -> str | None:
    """Where an MCP endpoint says its resource metadata is when it refuses a request (RFC 9728).

    The request is the first one of a client with no token. ``None`` when the server refuses it and
    names nothing, or serves it. Raises :class:`TransportError` on any other answer, or none.
    """
    endpoint = await guard_target(url, policy)
    try:
        reply = await exchange(
            endpoint,
            "POST",
            timeout=httpx.Timeout(number_setting("mcp_metadata_timeout_s")),
            headers={"accept": "application/json, text/event-stream", **IDENTITY_ENCODING_HEADERS},
            json_body={
                "jsonrpc": "2.0",
                "id": 1,
                "method": INITIALIZE,
                "params": initialize_params(),
            },
            read_refusal=False,
            client=client,
        )
    except httpx.HTTPError as exc:
        raise TransportError(
            f"{endpoint.origin} could not be reached: {network_failure(exc)}"
        ) from exc
    if reply.status < 300:
        return None
    if reply.status != 401:
        raise TransportError(
            f"{endpoint.origin} answered {reply.status} to a request without a token",
            status=reply.status,
        )
    named = _RESOURCE_METADATA.search(", ".join(reply.headers.get_list("www-authenticate")))
    return (named[1] or named[2]) if named else None

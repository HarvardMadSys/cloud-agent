"""Carrying MCP over HTTP: Streamable HTTP, and OAuth metadata.

**Streamable HTTP** sends each request as a POST and reads the answer from
either a JSON body or a short SSE stream, with messages the server initiates
arriving on those same replies and, optionally, on a long-lived GET stream. It
is the only HTTP transport the platform speaks: a server that offers only the
2024-11-05 HTTP+SSE transport is refused with a diagnosis that names Streamable
HTTP (:data:`NOT_STREAMABLE_HTTP`).

What the transport shares with the rest of the package:

- **The credential is bound to an origin.** It is attached when the request
  goes to the origin it belongs to and never otherwise, so a redirect to
  another host is a diagnosis rather than a leak.
- **Nothing is unbounded.** One message, one response, one stream, one wait and
  one whole call each have a limit, and exceeding one ends the exchange with an
  error instead of growing a buffer or holding a socket.
- **A server request is answered, not ignored.** ``elicitation/create`` and
  ``sampling/createMessage`` arrive while a call is in flight; the handler is
  injected, and a server whose request we cannot answer gets a JSON-RPC error
  rather than a hang.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpcore
import httpx

from cloud_agent.mcp.http_body import IDENTITY_ENCODING_HEADERS, iter_response_bytes
from cloud_agent.mcp.jsonrpc import (
    MCP_RESERVED_CODES,
    JsonRpcError,
    ProtocolViolation,
    UnsupportedProtocolVersion,
    decode,
    encode_error,
    encode_notification,
    encode_request,
    encode_result,
    id_key,
)
from cloud_agent.mcp.models import PREFERRED_PROTOCOL_VERSION, AuthKind, AuthProfile
from cloud_agent.mcp.net_policy import (
    EgressPolicy,
    EndpointRejected,
    NormalizedEndpoint,
    UncheckedTarget,
    check_addresses,
    dial_host,
    pinned_addresses,
    sanitize_headers,
    validate_endpoint,
)
from cloud_agent.mcp.network_failure import network_failure
from cloud_agent.mcp.oauth import MetadataFetcher
from cloud_agent.mcp.protocol import (
    INITIALIZED,
    ROOTS_LIST,
    Handshake,
    discover_server,
    initialize,
    negotiate_version,
    request_headers,
    request_meta,
)
from cloud_agent.mcp.sse import SseDecoder, SseError, SseEvent
from cloud_agent.mcp.tls import shared_tls_context
from cloud_agent.settings import number_setting

#: The header carrying the negotiated protocol revision.
PROTOCOL_VERSION_HEADER = "mcp-protocol-version"
#: The header carrying a server-assigned session.
SESSION_ID_HEADER = "mcp-session-id"

#: The largest response body this platform will read into memory.
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

#: What a connection is told when its address refuses every POST. A server that
#: offers only the 2024-11-05 HTTP+SSE transport answers a POST at its stream's
#: address with 405 or 404; the platform speaks Streamable HTTP only.
NOT_STREAMABLE_HTTP = (
    "this address does not accept MCP requests over Streamable HTTP (it answered "
    "{status} to a POST). Connect the server's Streamable HTTP address instead: "
    "a server that offers only the older HTTP+SSE transport (MCP 2024-11-05) is not "
    "supported."
)

#: What a connection is told when its address answers with something that is not
#: JSON at all. That is most often a web page: a site's home page or documentation
#: entered as the MCP address, or a sign-in or maintenance page in front of the
#: server. The JSON parser's own words describe the bytes, not what to change.
NOT_JSON_REPLY = (
    "this address answered with something other than an MCP server's JSON (a web "
    "page, for example): check that it is the MCP server's address"
)


async def read_bounded(response: httpx.Response) -> bytes:
    """Read a reply under :data:`MAX_RESPONSE_BYTES`, then release it.

    The limit has to be applied while the bytes arrive. ``await
    response.aread()`` -- and every non-streaming ``client.post`` that reads on
    the caller's behalf -- buffers whatever the server sends first and lets a
    caller object afterwards, which is a limit on what the platform *keeps*
    rather than on what it *allocates*. A server that is asked for a tool
    result, or that simply answers maliciously, chooses the size.

    Every caller issues its request with ``stream=True`` so this is the only
    place a body is read, and closes the response on both the success and the
    overflow path rather than returning a socket to the pool still unread.
    """
    chunks: list[bytes] = []
    total = 0
    try:
        try:
            async for chunk in iter_response_bytes(response):
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise TransportError(
                        "this server sent more data than the platform will read for one request",
                        kind="protocol_incompatible",
                    )
                chunks.append(chunk)
        except httpx.HTTPError as exc:
            # A failure *while reading* is the same class of event as one while
            # sending, and it has to arrive as one: a raw ``ReadTimeout``
            # escaping here skips every caller's diagnosis and leaves whatever
            # they were recording -- an approved call's outcome, above all --
            # without a terminal state.
            raise TransportError(
                f"the server stopped answering while it was replying: {network_failure(exc)}",
                kind="unreachable",
            ) from exc
    finally:
        await response.aclose()
    return b"".join(chunks)


class TransportError(RuntimeError):
    """Raised when a transport cannot carry a request, with a diagnosis kind."""

    def __init__(
        self,
        message: str,
        *,
        kind: str = "unreachable",
        status: int | None = None,
        payload: bytes = b"",
    ) -> None:
        """Record the diagnosis kind, any HTTP status and any body.

        The body is kept because era detection has to read it: a 400 carrying a
        recognised MCP error means a modern server, while a 400 with an empty or
        unparseable body means a handshake-era one. Deciding from the status
        alone gets one of the two wrong.
        """
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.payload = payload

    def modern_error(self) -> JsonRpcError | None:
        """The MCP-reserved error in this reply's body, if there is one."""
        if not self.payload:
            return None
        try:
            messages = decode(self.payload)
        except (JsonRpcError, ProtocolViolation, ValueError):
            return None
        for message in messages:
            if message.is_error:
                error = message.error()
                if error.code in MCP_RESERVED_CODES or isinstance(
                    error, UnsupportedProtocolVersion
                ):
                    return error
        return None


RequestHandler = Callable[[str, Mapping[str, Any]], Any]


@dataclass(frozen=True)
class RemoteTransportConfig:
    """Everything one remote transport needs, with the secret already resolved."""

    endpoint: NormalizedEndpoint
    auth: AuthProfile
    policy: EgressPolicy
    #: The static credential or OAuth access token, decrypted by the caller.
    secret: str | None = None
    #: Extra user-configured headers, already sanitized.
    headers: Mapping[str, str] = field(default_factory=dict)
    protocol_version: str = ""
    session_id: str | None = None
    request_timeout: float | None = None
    connect_timeout: float | None = None
    #: Overrides the scheme check for a deployment that allows plain HTTP. Set
    #: only by the caller that holds that policy.
    allow_plain_http: bool = False


def _request_timeout(config: RemoteTransportConfig) -> float:
    if config.request_timeout is not None:
        return config.request_timeout
    return number_setting("mcp_request_timeout_s")


def _connect_timeout(config: RemoteTransportConfig) -> float:
    if config.connect_timeout is not None:
        return config.connect_timeout
    return number_setting("mcp_connect_timeout_s")


def _http_timeout(config: RemoteTransportConfig) -> httpx.Timeout:
    return httpx.Timeout(_request_timeout(config), connect=_connect_timeout(config))


@contextlib.asynccontextmanager
async def _call_deadline(config: RemoteTransportConfig, method: str) -> AsyncIterator[None]:
    """Bound one whole call -- request, reply and any stream -- by the request timeout.

    httpx's timeouts are per operation: each read may take that long, so a
    server that keeps its reply stream alive with comments, or trickles a body
    a few bytes at a time, never trips one. The request timeout is how long
    one call to a server may take, so it is applied to the call as a whole.
    """
    try:
        async with asyncio.timeout(_request_timeout(config)):
            yield
    except TimeoutError as exc:
        raise TransportError(
            f"the server did not answer {method!r} before the timeout",
            kind="unreachable",
        ) from exc


def _auth_headers(config: RemoteTransportConfig) -> dict[str, str]:
    """Build the outbound credential headers for one request."""
    if config.auth.kind is AuthKind.NONE or not config.secret:
        return {}
    if config.auth.kind is AuthKind.STATIC:
        try:
            return config.auth.header.render(config.secret)
        except EndpointRejected as exc:
            raise TransportError(str(exc), kind="blocked_target") from exc
    return {"Authorization": f"Bearer {config.secret}"}


def merge_headers(base: dict[str, str], extra: Mapping[str, str]) -> dict[str, str]:
    """Overlay ``extra`` on ``base``, treating one header name as one name.

    HTTP header names are case-insensitive and ``dict`` keys are not, so a plain
    ``update`` keeps *both* spellings when a connection writes ``authorization``
    and the platform writes ``Authorization``. httpx then sends both, the server
    picks one, and the credential meant to replace the sandbox's token may be
    the one that loses. This is the same merge the relay's proxy performs, and
    for the same reason.
    """
    merged = dict(base)
    for name, value in extra.items():
        for existing in [key for key in merged if key.lower() == name.lower()]:
            del merged[existing]
        merged[name] = value
    return merged


def build_headers(config: RemoteTransportConfig, *, body: bool) -> dict[str, str]:
    """Assemble the header set for one outbound request.

    User headers are applied first and the credential last, so a connection
    cannot configure its way over the credential the platform resolved -- which
    is what would otherwise let a pasted ``Authorization`` header outlive a
    re-authorization.
    """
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
    headers = merge_headers(headers, sanitize_headers(config.headers))
    return merge_headers(headers, _auth_headers(config))


class _HttpCore:
    """Shared request plumbing: address checks, headers, body limits."""

    def __init__(
        self,
        config: RemoteTransportConfig,
        client: httpx.AsyncClient,
        *,
        owns_client: bool = False,
    ) -> None:
        """Hold one client for the life of the transport."""
        self._config = config
        self._client = client
        self._owns_client = owns_client
        self._session_id = config.session_id
        self._protocol_version = config.protocol_version
        # ``modern`` until a probe says otherwise: the current revision is the
        # one a new server is most likely to speak, and the handshake is the
        # fallback rather than the default.
        self._era = "modern"
        self.on_server_request: RequestHandler | None = None

    async def aclose(self) -> None:
        """Release the HTTP pool only when this transport created it."""
        if self._owns_client:
            await self._client.aclose()

    @property
    def session_id(self) -> str | None:
        """The session the server assigned, if any."""
        return self._session_id

    @property
    def protocol_version(self) -> str:
        """The revision in force for this connection."""
        return self._protocol_version

    def set_protocol_version(self, version: str) -> None:
        """Record the revision the handshake or discovery agreed to."""
        self._protocol_version = version

    def set_era(self, era: str) -> None:
        """Record which shape this connection turned out to use."""
        if era not in ("modern", "handshake"):
            raise ValueError(f"unknown protocol era: {era!r}")
        self._era = era

    @property
    def era(self) -> str:
        """``modern`` for per-request metadata, ``handshake`` for initialize."""
        return self._era

    @property
    def stateless(self) -> bool:
        """Whether this connection carries its version on every request."""
        return self._era == "modern"

    def _config_with_state(self) -> RemoteTransportConfig:
        """The config, with anything learned since construction folded in."""
        return RemoteTransportConfig(
            endpoint=self._config.endpoint,
            auth=self._config.auth,
            policy=self._config.policy,
            secret=self._config.secret,
            headers=self._config.headers,
            protocol_version=self._protocol_version,
            session_id=self._session_id,
            request_timeout=self._config.request_timeout,
            connect_timeout=self._config.connect_timeout,
            allow_plain_http=self._config.allow_plain_http,
        )

    def _capture(self, response: httpx.Response) -> None:
        """Record the session and revision a response assigned."""
        session = response.headers.get(SESSION_ID_HEADER)
        if session:
            self._session_id = session
        version = response.headers.get(PROTOCOL_VERSION_HEADER)
        if version:
            self._protocol_version = version

    async def _guard(self, url: str) -> NormalizedEndpoint:
        """Validate a URL and the addresses it resolves to before dialling it."""
        return await guard_target(url, self._config.policy, origin=self._config.endpoint.origin)

    async def _answer_server_request(self, message: Any) -> bytes | None:
        """Answer a server-initiated request, or refuse it explicitly."""
        if not message.is_request:
            return None
        handler = self.on_server_request
        if handler is None:
            if message.method == ROOTS_LIST:
                return encode_result(message.raw_id, {"roots": []})
            return encode_error(
                message.raw_id,
                JsonRpcError(-32601, f"this platform does not handle {message.method!r}"),
            )
        try:
            result = handler(message.method or "", message.params)
            if asyncio.iscoroutine(result):
                result = await result
        except JsonRpcError as exc:
            return encode_error(message.raw_id, exc)
        except Exception:
            return encode_error(
                message.raw_id, JsonRpcError(-32603, "the platform could not answer")
            )
        return encode_result(message.raw_id, result)

    async def _route_sse_message(
        self,
        message: Any,
        *,
        expect_key: str | None,
        results: list[Any],
        poster: Callable[[bytes], Any] | None,
    ) -> bool:
        """Route one decoded SSE message; True when it is the expected response."""
        if message.is_response:
            if expect_key is not None and message.key == expect_key:
                return True
            results.append(message)
            return False
        if self.stateless:
            # The revision forbids a server from sending requests
            # of its own; it answers with ``InputRequiredResult``
            # instead. Answering here would be inventing a
            # mechanism this server does not have, so the message
            # is passed to the caller as-is.
            results.append(message)
            return False
        reply = await self._answer_server_request(message)
        if reply is not None and poster is not None:
            # The answer is a request of its own, so its reply is
            # one more body that has to be read and released.
            # Dropping it hands a streaming response back to the
            # pool while it still holds its connection, which a
            # server that asks a question per call turns into a
            # leak of one connection per call.
            answered = await poster(reply)
            if answered is not None:
                try:
                    await read_bounded(answered)
                finally:
                    await answered.aclose()
        return False

    async def _drain_sse(
        self,
        response: httpx.Response,
        *,
        expect_key: str | None,
        poster: Callable[[bytes], Any] | None = None,
    ) -> list[Any]:
        """Read an SSE reply, returning the result for ``expect_key`` if given."""
        decoder = SseDecoder()
        results: list[Any] = []
        found: Any = None
        total = 0
        try:
            async for chunk in iter_response_bytes(response):
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise TransportError(
                        "this server sent more data than the platform will read for one request",
                        kind="protocol_incompatible",
                    )
                for event in decoder.feed(chunk):
                    if not event.data:
                        continue
                    try:
                        payload = event.json()
                    except SseError:
                        continue
                    messages = payload if isinstance(payload, list) else [payload]
                    for raw in messages:
                        if not isinstance(raw, Mapping):
                            continue
                        message = decode(json.dumps(raw))[0]
                        if await self._route_sse_message(
                            message, expect_key=expect_key, results=results, poster=poster
                        ):
                            found = message
                    if found is not None:
                        # The answer is in, and nothing after it changes it. A
                        # server that holds the stream open afterwards -- with
                        # keep-alive comments, say -- would otherwise hold this
                        # call, its socket and its session for as long as it
                        # liked. The caller closes the response.
                        return [found]
            found = _expected_in_tail(decoder.close(), expect_key)
        except SseError as exc:
            raise TransportError(
                "the server sent an invalid or oversized SSE event",
                kind="protocol_incompatible",
            ) from exc
        except httpx.HTTPError as exc:
            # Same conversion as :func:`read_bounded`: a transport failure while
            # reading must reach the caller as the error it already handles, or
            # the record it was keeping -- an approved call's outcome, above all
            # -- never gets a terminal state.
            raise TransportError(
                f"the server stopped answering while it was replying: {network_failure(exc)}",
                kind="unreachable",
            ) from exc
        if found is not None:
            return [found]
        return results


def _expected_in_tail(events: list[SseEvent], expect_key: str | None) -> Any:
    """The last response for ``expect_key`` among the events a closed stream flushed."""
    found: Any = None
    for event in events:
        if event.data:
            try:
                payload = event.json()
            except SseError:
                continue
            for raw in payload if isinstance(payload, list) else [payload]:
                if isinstance(raw, Mapping):
                    message = decode(json.dumps(raw))[0]
                    if message.is_response and expect_key is not None and message.key == expect_key:
                        found = message
    return found


async def guard_target(
    url: str,
    policy: EgressPolicy,
    *,
    origin: str | None = None,
) -> NormalizedEndpoint:
    """Validate a URL and every address it resolves to before anything dials it.

    Module level so that every dial is checked by the same rule: a transport's
    requests, its session's DELETE, and any target found before a transport
    exists. A rule enforced at one of them and not another is not a rule --
    the path that skips it becomes the way in.

    ``origin`` binds the target to the one the credential belongs to. It is
    optional because a connection's own endpoint is a target the registry
    already chose, and required for the URLs a server hands back, which the
    transports then follow.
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
    try:
        loop = asyncio.get_running_loop()
        # Resolved under the name that will be dialled, not the one typed:
        # ``getaddrinfo`` uses the 2003 IDNA codec, so a unicode label would be
        # looked up as a different domain from the one the connection uses.
        host = dial_host(endpoint.host)
        infos = await loop.getaddrinfo(host, endpoint.port, type=0)
        addresses = {str(info[4][0]) for info in infos}
        check_addresses(endpoint.host, addresses, policy)
    except EndpointRejected as exc:
        raise TransportError(str(exc), kind=exc.kind) from exc
    except OSError as exc:
        raise TransportError(
            f"{endpoint.host} could not be resolved: {network_failure(exc)}"
        ) from exc
    return endpoint


class StreamableHttpTransport(_HttpCore):
    """One MCP connection over Streamable HTTP."""

    def __init__(
        self,
        config: RemoteTransportConfig,
        client: httpx.AsyncClient,
        *,
        owns_client: bool = False,
    ) -> None:
        """Build a transport; :func:`connect_streamable` establishes a session."""
        super().__init__(config, client, owns_client=owns_client)
        self._next_id = 0

    def _new_id(self) -> str:
        """Allocate a request id, unique within this connection."""
        self._next_id += 1
        return f"c{self._next_id}"

    def _params_for(self, params: Mapping[str, Any] | None) -> dict[str, Any] | None:
        """Add the per-request metadata a stateless-era server requires."""
        if not self.stateless:
            return dict(params) if params is not None else None
        merged: dict[str, Any] = dict(params or {})
        merged["_meta"] = request_meta(self._protocol_version)
        return merged

    async def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        input_schema: Mapping[str, Any] | None = None,
    ) -> Any:
        """Send one request and return its result, within the call's deadline."""
        async with _call_deadline(self._config, method):
            return await self._exchange(method, params, input_schema=input_schema)

    async def _exchange(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        *,
        input_schema: Mapping[str, Any] | None,
    ) -> Any:
        """Send one request and return its result."""
        request_id = self._new_id()
        request_params = self._params_for(params)
        body = encode_request(request_id, method, request_params)

        async def post(payload: bytes) -> httpx.Response:
            return await self._post(
                payload, method=method, params=request_params, input_schema=input_schema
            )

        response = await post(body)
        try:
            await self._raise_for_status(response, method)
            self._capture(response)
            content_type = response.headers.get("content-type", "")
            if content_type.startswith("text/event-stream"):
                messages = await self._drain_sse(
                    response, expect_key=id_key(request_id), poster=post
                )
                for message in messages:
                    if message.key == id_key(request_id):
                        return message.result()
                raise TransportError(
                    f"the server did not answer {method!r} on the stream it opened",
                    kind="protocol_incompatible",
                )
            payload = await read_bounded(response)
            if response.status_code == 202:
                # Accepted, with no body: the only valid shape for a notification.
                return None
            try:
                messages = decode(payload)
            except JsonRpcError as exc:
                # A body that is not text, or not JSON, is refused from the
                # parser's error, whose words stay in the traceback.
                cause = exc.__cause__
                if not isinstance(cause, ValueError):
                    raise
                raise TransportError(NOT_JSON_REPLY, kind="protocol_incompatible") from cause
            for message in messages:
                if message.is_response and message.key == id_key(request_id):
                    return message.result()
            if not messages:
                raise TransportError(
                    f"the server sent no reply to {method!r}", kind="protocol_incompatible"
                )
            raise TransportError(
                f"the server's reply to {method!r} did not carry that request's id",
                kind="protocol_incompatible",
            )
        finally:
            await response.aclose()

    async def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        """Send one notification, which expects no reply.

        A stateless-era server defines no client notifications over HTTP, so
        this is used only where the revision allows it. It is kept because the
        handshake era does use them -- ``notifications/initialized`` above all.
        """
        request_params = dict(params) if params is not None else None
        async with _call_deadline(self._config, method):
            response = await self._post(
                encode_notification(method, request_params), method=method, params=request_params
            )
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
        method: str = "",
        params: Mapping[str, Any] | None = None,
        input_schema: Mapping[str, Any] | None = None,
    ) -> httpx.Response:
        """POST one JSON-RPC payload to the endpoint."""
        config = self._config_with_state()
        await self._guard(config.endpoint.url)
        headers = build_headers(config, body=True)
        if self.stateless and method:
            headers = merge_headers(
                headers, request_headers(method, params, input_schema=input_schema)
            )
        request = self._client.build_request(
            "POST",
            config.endpoint.url,
            content=payload,
            headers=headers,
            timeout=_http_timeout(config),
        )
        try:
            # Streamed, deliberately. A reply that is read on the caller's
            # behalf is a reply the server can hold open waiting for an answer
            # to a request of its own -- the client waiting for the body, the
            # server waiting for the client -- and it is one whose size nothing
            # here has seen until it is already in memory.
            return await self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise TransportError(
                f"the server could not be reached: {network_failure(exc)}"
            ) from exc

    async def _raise_for_status(self, response: httpx.Response, method: str) -> None:
        """Turn an HTTP failure into a diagnosis, without reading the body."""
        if response.status_code in (401, 403):
            raise TransportError(
                "the server rejected this connection's credential; reconnect it",
                kind="needs_authorization",
                status=response.status_code,
            )
        if response.status_code == 404:
            raise TransportError(
                f"the server has no MCP endpoint at that address ({method})",
                kind="unreachable",
                status=404,
            )
        if response.status_code >= 400:
            # The body is read here, unlike on the success path, because era
            # detection and the caller's diagnosis both need it: it is the only
            # thing that distinguishes a modern server refusing a version from
            # a handshake-era server that has never heard of the request.
            try:
                payload = await read_bounded(response)
            except httpx.HTTPError:
                payload = b""
            raise TransportError(
                f"the server answered {response.status_code} to {method!r}",
                kind="protocol_incompatible",
                status=response.status_code,
                payload=payload,
            )

    async def terminate(self) -> None:
        """End the session, when the server issued one.

        A stateless-era server issues none and answers DELETE with 405, so this
        is a no-op there rather than a request that is expected to fail.

        The DELETE is a dial of its own and is checked like one. It is also the
        dial most likely to arrive without a pin: sessions are closed by
        whatever task notices they are superseded, which is not the task that
        opened them -- so the check runs here, in this task, rather than being
        inherited from the call that created the session.
        """
        if not self._session_id or self.stateless:
            return
        config = self._config_with_state()
        try:
            await self._guard(config.endpoint.url)
            request = self._client.build_request(
                "DELETE",
                config.endpoint.url,
                headers=build_headers(config, body=False),
                timeout=_http_timeout(config),
            )
            response = await self._client.send(request, stream=True)
            try:
                await read_bounded(response)
            finally:
                await response.aclose()
        except (httpx.HTTPError, TransportError):
            # Best effort: a session that has already timed out upstream is a
            # normal outcome, and failing the caller's disconnect over it would
            # leave a credential in place for a connection it wanted gone.
            return
        finally:
            self._session_id = None


def build_client(config: RemoteTransportConfig) -> httpx.AsyncClient:
    """Build the HTTP client a transport dials with.

    Redirects are not followed, deliberately: a redirect re-sends this
    connection's credential to whatever host the response names, and the
    legitimate case for one -- a canonical MCP URL -- is rare enough that
    reporting it as a misconfiguration costs less than getting it wrong.

    Each session gets its own client and pinned transport, verifying with
    the process's shared TLS context (:mod:`cloud_agent.mcp.tls`) rather
    than loading the CA bundle again for every session.
    """
    return httpx.AsyncClient(
        timeout=_http_timeout(config),
        follow_redirects=False,
        headers=IDENTITY_ENCODING_HEADERS,
        transport=pinned_transport(verify=shared_tls_context()),
    )


def pinned_transport(**kwargs: Any) -> httpx.AsyncHTTPTransport:
    """An HTTP transport whose pool dials the address the policy checked.

    The check and the dial are two lookups, and a rebinding name answers them
    differently: the first says the public address the policy allows, the
    second the private one it does not. Pinning removes the second lookup, so
    what was validated is what is connected to. The TLS handshake still names
    the original host -- httpcore keeps the origin, not the dialled address, as
    the server name -- so the certificate is verified against the name the
    owner approved.

    httpx builds the connection pool itself and has no hook for its network
    backend, so the backend is replaced on the pool it built. Missing internals
    raise rather than quietly dialling by name: a pin that silently stops being
    applied is exactly the failure this exists to prevent.

    Passing an explicit transport also takes ``HTTP_PROXY`` and friends out of
    upstream MCP traffic, which is the intended reading of the egress policy: a
    proxy is a second destination that nothing here validated.
    """
    transport = httpx.AsyncHTTPTransport(**kwargs)
    pool = getattr(transport, "_pool", None)
    backend = getattr(pool, "_network_backend", None)
    if pool is None or backend is None:
        raise RuntimeError("httpx no longer exposes the connection pool this address pin needs")
    pool._network_backend = _PinnedNetworkBackend(backend)
    return transport


class _PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Dial a checked name at its checked address.

    Everything the platform dials goes through one of these, because every
    client it builds is built by :func:`pinned_transport`. A name this task
    never checked has no pin and is dialled by name, which is what the code did
    before this existed -- the pin only ever narrows where a checked name lands.
    """

    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        """Wrap the backend that would otherwise resolve the name again."""
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Open a TCP stream to one of the addresses this task validated.

        Every address the check saw is tried, in the order the resolver gave
        them, and the next one is used when a connection fails: a dual-stack
        name whose IPv6 route is missing still has its IPv4 address, which the
        same check approved. Falling back is not a widening -- the alternatives
        were validated together -- and stopping at the first address would
        turn a working connection into an unreachable one.

        The attempts share one connect budget rather than each taking the whole
        timeout: three addresses at forty milliseconds is a hundred and twenty
        milliseconds of waiting, which is three times what the caller asked
        for. A name nothing checked is refused instead of dialled, because a
        fallback to the resolver is precisely the lookup this removes.
        """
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

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> Any:
        """Open a unix socket; nothing here resolves, so nothing is pinned."""
        return await self._inner.connect_unix_socket(
            path, timeout=timeout, socket_options=socket_options
        )

    async def sleep(self, seconds: float) -> None:
        """Delegate a retry backoff to the wrapped backend."""
        await self._inner.sleep(seconds)


async def _discover_modern(transport: StreamableHttpTransport) -> Handshake:
    """Discover a modern server, retrying once with a revision it advertises."""
    try:
        handshake = await discover_server(transport)
    except UnsupportedProtocolVersion as exc:
        if not exc.supported:
            raise
        transport.set_protocol_version(negotiate_version(exc.supported))
        handshake = await discover_server(transport)
    except TransportError as exc:
        # Over HTTP an unsupported version arrives as a 400 whose *body*
        # carries the code, so the status check has already turned it into a
        # transport error by the time it could be recognised. Read the body
        # back: the retry is the whole reason the server is told which
        # revisions it does implement.
        error = exc.modern_error()
        if not isinstance(error, UnsupportedProtocolVersion) or not error.supported:
            raise
        transport.set_protocol_version(negotiate_version(error.supported))
        handshake = await discover_server(transport)
    return handshake


async def connect_streamable(
    config: RemoteTransportConfig,
    *,
    client: httpx.AsyncClient | None = None,
) -> tuple[StreamableHttpTransport, Handshake]:
    """Open an HTTP connection, detecting which protocol era the server speaks.

    The two eras cannot be told apart from the address, and sending the wrong
    one produces an error that reads like the server's fault. So the current
    revision is tried first, and what comes back decides:

    - a discovery result, or any MCP-reserved error code, means a modern server;
      an unsupported-version error is retried once with a version it advertises;
    - a rejected request whose body carries no readable MCP error means a server
      that predates the per-request shape, so the handshake is used instead;
    - a plain ``method not found`` means the same thing, whatever status carried
      it. A server that has never heard of ``server/discover`` says so with the
      ordinary JSON-RPC code, and treating that as a modern refusal would fail
      the connection against every server the handshake era actually covers.

    A server that answers none of these ways is reported with the error from the
    attempt that got furthest, rather than with a guess about which era it is.
    The one exception is an address that refuses both POSTs with 404 or 405:
    that is what a server offering only the 2024-11-05 HTTP+SSE transport
    answers at its stream's address, so the error says to connect the server's
    Streamable HTTP address instead (:data:`NOT_STREAMABLE_HTTP`).
    """
    owned = client is None
    http = client or build_client(config)
    transport = StreamableHttpTransport(config, http, owns_client=owned)
    transport.set_era("modern")
    transport.set_protocol_version(config.protocol_version or PREFERRED_PROTOCOL_VERSION)
    try:
        handshake = await _discover_modern(transport)
        transport.set_protocol_version(handshake.protocol_version)
        return transport, handshake
    except TransportError as exc:
        if exc.modern_error() is not None:
            # A modern server answered and refused this particular request.
            # Falling back would ask it to initialize, which it removed.
            if owned:
                await http.aclose()
            raise
        modern_error = exc
    except JsonRpcError as exc:
        if exc.code in MCP_RESERVED_CODES:
            # An MCP-reserved code over a success status is still a modern
            # server describing this request, not a handshake-era one failing
            # to understand it.
            if owned:
                await http.aclose()
            raise
        # Anything else is the pre-stateless way of saying "no such method".
        modern_error = TransportError(str(exc), kind="protocol_incompatible")
    except BaseException:
        if owned:
            await http.aclose()
        raise

    transport.set_era("handshake")
    transport.set_protocol_version("")
    try:
        handshake = await _fallback_handshake(transport, modern_error)
    except BaseException:
        if owned:
            await http.aclose()
        raise
    return transport, handshake


async def _fallback_handshake(
    transport: StreamableHttpTransport, modern_error: TransportError
) -> Handshake:
    """The handshake after a failed discovery, naming Streamable HTTP when both POSTs were refused."""
    try:
        return await _handshake(transport)
    except TransportError as exc:
        if exc.status in (404, 405) and modern_error.status in (404, 405):
            raise TransportError(
                NOT_STREAMABLE_HTTP.format(status=exc.status), kind=exc.kind, status=exc.status
            ) from exc
        raise


async def _handshake(transport: StreamableHttpTransport) -> Handshake:
    """Agree a revision through ``initialize``, then tell the server we are ready.

    The handshake is not finished until ``notifications/initialized`` is sent:
    the lifecycle requires it before any other request, and a server that
    enforces that -- the Python SDK in stateful mode -- refuses the catalogue
    and every call until it arrives. It is sent after the agreed revision is
    recorded, so it carries the version header every request after
    initialization must.
    """
    handshake = await initialize(transport)
    transport.set_protocol_version(handshake.protocol_version)
    await transport.notify(INITIALIZED)
    return handshake


@dataclass
class HttpMetadataFetcher(MetadataFetcher):
    """Fetch OAuth metadata documents under the same egress policy.

    Deliberately not a second HTTP client with its own settings: the policy,
    the redirect refusal and the size limit are the same ones the MCP endpoint
    gets, because every hole in this feature comes from a second code path that
    was written later and checks less.
    """

    client: httpx.AsyncClient | None = None
    timeout: float | None = None

    async def fetch_json(
        self,
        url: str,
        *,
        policy: EgressPolicy,
        headers: Mapping[str, str] | None = None,
    ) -> tuple[Mapping[str, Any], Mapping[str, str]]:
        """Fetch and decode one JSON document."""
        try:
            endpoint = validate_endpoint(url, policy)
        except EndpointRejected as exc:
            raise TransportError(str(exc), kind=exc.kind) from exc
        try:
            loop = asyncio.get_running_loop()
            # The dialler's spelling again: a metadata document lives on the
            # same name the endpoint does, and resolving a different one would
            # check addresses that nothing connects to.
            host = dial_host(endpoint.host)
            infos = await loop.getaddrinfo(host, endpoint.port, type=0)
            check_addresses(endpoint.host, {str(info[4][0]) for info in infos}, policy)
        except EndpointRejected as exc:
            raise TransportError(str(exc), kind=exc.kind) from exc
        except OSError as exc:
            raise TransportError(
                f"{endpoint.host} could not be resolved: {network_failure(exc)}"
            ) from exc
        owned = self.client is None
        timeout = httpx.Timeout(
            self.timeout if self.timeout is not None else number_setting("mcp_metadata_timeout_s")
        )
        client = self.client or httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            headers=IDENTITY_ENCODING_HEADERS,
            transport=pinned_transport(verify=shared_tls_context()),
        )
        try:
            request = client.build_request(
                "GET",
                endpoint.url,
                headers={
                    "accept": "application/json",
                    **dict(headers or {}),
                    **IDENTITY_ENCODING_HEADERS,
                },
                timeout=timeout,
            )
            response = await client.send(request, stream=True)
            try:
                if response.status_code >= 400:
                    raise TransportError(
                        f"{endpoint.origin} answered {response.status_code} for its metadata",
                        kind="unreachable",
                        status=response.status_code,
                    )
                payload = await read_bounded(response)
                response_headers = dict(response.headers.items())
            finally:
                await response.aclose()
        except httpx.HTTPError as exc:
            raise TransportError(
                f"{endpoint.origin} could not be reached: {network_failure(exc)}"
            ) from exc
        finally:
            if owned:
                await client.aclose()
        try:
            document = json.loads(payload or b"{}")
        except (json.JSONDecodeError, ValueError) as exc:
            # The parser's own text -- "Expecting value: line 1 column 1 (char
            # 0)" -- says nothing the owner can act on; the traceback keeps it.
            raise TransportError("that metadata document is not JSON") from exc
        if not isinstance(document, Mapping):
            raise TransportError("that metadata document is not a JSON object")
        return document, response_headers


__all__ = [
    "MAX_RESPONSE_BYTES",
    "NOT_STREAMABLE_HTTP",
    "PROTOCOL_VERSION_HEADER",
    "SESSION_ID_HEADER",
    "HttpMetadataFetcher",
    "RemoteTransportConfig",
    "StreamableHttpTransport",
    "TransportError",
    "build_client",
    "build_headers",
    "connect_streamable",
    "guard_target",
    "merge_headers",
]

"""The HTTP transport, tested where it decides rather than where it dials."""

from __future__ import annotations

import asyncio
import json
import socket
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING, Any

import httpcore
import httpx
import pytest

from cloud_agent.mcp import transports
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

from cloud_agent.mcp.jsonrpc import JsonRpcError, MessageTooLarge
from cloud_agent.mcp.models import (
    HANDSHAKE_PROTOCOL_VERSIONS,
    PREFERRED_PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    AuthKind,
    AuthProfile,
    HeaderAuth,
)
from cloud_agent.mcp.protocol import ProtocolError, initialize_params, negotiate_version
from cloud_agent.mcp.transports import (
    NOT_STREAMABLE_HTTP,
    RemoteTransportConfig,
    StreamableHttpTransport,
    TransportError,
    build_client,
    build_headers,
    connect_streamable,
    guard_target,
)
from cloud_agent.outbound.addresses import (
    EgressPolicy,
    normalize_url,
)

pytestmark = pytest.mark.asyncio

#: A literal loopback address, so the egress guard needs no resolver. The
#: private rule is widened for it the way a deployment with MCP servers on a
#: private network widens it; the scheme rule stays at its https default because the
#: mocked transport never opens a socket.
_URL = "https://127.0.0.1:9/mcp"


def _config(**overrides: Any) -> RemoteTransportConfig:
    settings: dict[str, Any] = {
        "endpoint": normalize_url(_URL),
        "auth": AuthProfile(kind=AuthKind.NONE),
        "policy": lambda: EgressPolicy(allow_private=True),
        "secret": None,
    }
    settings.update(overrides)
    return RemoteTransportConfig(**settings)


def _client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _json_body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content or b"{}")


def _reply(request: httpx.Request, result: Any, **headers: str) -> httpx.Response:
    body = json.loads(request.content or b"{}")
    return httpx.Response(
        200,
        json={"jsonrpc": "2.0", "id": body.get("id"), "result": result},
        headers={"content-type": "application/json", **headers},
    )


async def test_an_existing_transport_uses_the_updated_timeouts(monkeypatch):
    values = {"mcp_request_timeout_s": 120.0, "mcp_connect_timeout_s": 10.0}
    monkeypatch.setattr(
        transports, "number_setting", lambda name: values.get(name, number_setting(name))
    )
    timeouts = []

    def handle(request):
        timeouts.append(request.extensions["timeout"])
        return _reply(request, {"tools": []})

    async with _client(handle) as http:
        transport = StreamableHttpTransport(_config(), http)
        # A JSON reply, the common case, is read directly.
        assert await transport.request("tools/list") == {"tools": []}
        values.update(mcp_request_timeout_s=31.0, mcp_connect_timeout_s=2.0)
        await transport.request("tools/list")
    assert [timeout["read"] for timeout in timeouts] == [120, 31]
    assert [timeout["connect"] for timeout in timeouts] == [10, 2]


def _sse(payloads: list[Any], **headers: str) -> httpx.Response:
    frames = b"".join(b"data: " + json.dumps(payload).encode() + b"\n\n" for payload in payloads)
    return httpx.Response(
        200,
        content=frames,
        headers={"content-type": "text/event-stream", **headers},
    )


class TestHeaders:
    """What actually goes out, and what must not."""

    async def test_the_platform_credential_wins_under_the_same_name(self) -> None:
        """Header names are case-insensitive; ``dict`` keys are not."""
        config = _config(
            auth=AuthProfile(kind=AuthKind.STATIC, header=HeaderAuth(header_name="Accept")),
            secret="connection-credential",
        )
        headers = build_headers(config, body=True)
        sent = [value for key, value in headers.items() if key.lower() == "accept"]
        assert sent == ["Bearer connection-credential"]
        assert headers["content-type"] == "application/json"

    async def test_an_oauth_credential_is_a_bearer_token(self) -> None:
        """Whatever the profile, the header this platform sends is one form."""
        config = _config(
            auth=AuthProfile(
                kind=AuthKind.OAUTH,
                oauth=__import__("cloud_agent.mcp.models", fromlist=["OAuthProfile"]).OAuthProfile(
                    issuer="https://issuer.example.com"
                ),
            ),
            secret="oauth-access-token",
        )
        headers = build_headers(config, body=True)
        assert any(
            key.lower() == "authorization" and value == "Bearer oauth-access-token"
            for key, value in headers.items()
        )

    async def test_a_stateless_tool_call_sends_annotated_argument_headers(self) -> None:
        """GitHub's remote server answers 400 when these headers are missing."""
        seen: list[httpx.Headers] = []

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers)
            return _reply(request, {"content": [{"type": "text", "text": "ok"}]})

        schema = {
            "type": "object",
            "properties": {
                "owner": {"type": "string", "x-mcp-header": "owner"},
                "repo": {"type": "string", "x-mcp-header": "repo"},
            },
        }
        async with _client(handle) as http:
            transport = StreamableHttpTransport(
                _config(protocol_version="2026-07-28"), http, owns_client=False
            )
            await transport.request(
                "tools/call",
                {"name": "get_file_contents", "arguments": {"owner": "acme", "repo": "demo"}},
                input_schema=schema,
            )
            transport.stateless = False
            await transport.request(
                "tools/call",
                {"name": "get_file_contents", "arguments": {"owner": "acme", "repo": "demo"}},
                input_schema=schema,
            )
        assert seen[0]["mcp-method"] == "tools/call"
        assert seen[0]["mcp-name"] == "get_file_contents"
        assert seen[0]["mcp-param-owner"] == "acme"
        assert seen[0]["mcp-param-repo"] == "demo"
        assert "mcp-method" not in seen[1]
        assert "mcp-param-owner" not in seen[1]


class TestStatuses:
    """Turning an HTTP answer into an action the owner can take."""

    @pytest.mark.parametrize("status", [401])
    async def test_a_refused_credential_asks_for_a_reconnect(self, status: int) -> None:
        """The only failure here the owner can fix themselves."""
        client = _client(lambda request: httpx.Response(status, content=b"{}"))
        transport = StreamableHttpTransport(_config(), client)
        with pytest.raises(TransportError) as raised:
            await transport.request("tools/list")
        assert raised.value.kind == "needs_authorization"
        assert raised.value.status == status
        await client.aclose()


class TestStreamableReplies:
    """Finding the answer, whichever shape it arrives in."""

    async def test_the_answer_is_found_after_a_progress_notification(self) -> None:
        """A stream carries everything the server has to say, not only the reply."""
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(_json_body(request))
            return _sse(
                [
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/progress",
                        "params": {"progress": 1},
                    },
                    {"jsonrpc": "2.0", "id": seen["id"], "result": {"ok": True}},
                ]
            )

        client = _client(handler)
        transport = StreamableHttpTransport(_config(), client)
        assert await transport.request("tools/call") == {"ok": True}
        await client.aclose()

    async def test_a_reply_carrying_another_id_is_reported_not_returned(self) -> None:
        """A response to something else is a protocol fault, not this answer."""
        client = _client(
            lambda request: httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": "not-ours", "result": {}},
                headers={"content-type": "application/json"},
            )
        )
        transport = StreamableHttpTransport(_config(), client)
        with pytest.raises(TransportError) as raised:
            await transport.request("tools/list")
        assert raised.value.kind == "protocol_incompatible"
        await client.aclose()


class TestEraDetection:
    """Which shape the server turned out to speak."""

    async def test_the_handshake_is_confirmed_before_any_other_request(self) -> None:
        """A handshake-era server falls back to ``initialize``, which is then confirmed."""
        methods: list[str] = []
        confirmed: list[httpx.Request] = []

        def refusal(body: dict[str, Any], code: int, message: str) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "error": {"code": code, "message": message},
                },
                headers={"content-type": "application/json"},
            )

        def handler(request: httpx.Request) -> httpx.Response:
            body = _json_body(request)
            method = body.get("method")
            methods.append(str(method))
            if method == "server/discover":
                return refusal(body, -32601, "method not found")
            if method == "initialize":
                return _reply(
                    request,
                    {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}},
                    **{"mcp-session-id": "sess-7"},
                )
            if method == "notifications/initialized":
                confirmed.append(request)
                return httpx.Response(202)
            if not confirmed:
                return refusal(body, -32602, "Received request before initialization was complete")
            return _reply(request, {"tools": []})

        client = _client(handler)
        transport, handshake = await connect_streamable(_config(), client=client)
        assert methods == ["server/discover", "initialize", "notifications/initialized"]
        assert handshake.protocol_version == "2025-06-18"
        assert await transport.request("tools/list") == {"tools": []}
        assert len(confirmed) == 1
        assert "id" not in _json_body(confirmed[0])
        assert confirmed[0].headers["mcp-protocol-version"] == "2025-06-18"
        assert confirmed[0].headers["mcp-session-id"] == "sess-7"
        assert not transport.stateless
        await client.aclose()

    @pytest.mark.parametrize(
        "answers", ["2025-06-18", "2025-03-26", "2024-11-05", None], ids=lambda v: v or "as asked"
    )
    async def test_a_server_of_an_earlier_revision_is_usable(self, answers: str | None) -> None:
        """Servers built on an earlier SDK name their own revision; others repeat the client's."""
        sent: list[tuple[str, str | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = _json_body(request)
            method = str(body.get("method"))
            sent.append((method, request.headers.get("mcp-protocol-version")))
            if method == "server/discover":
                return httpx.Response(400, text="Bad Request: no session")
            if method == "initialize":
                agreed = answers or body["params"]["protocolVersion"]
                return _reply(request, {"protocolVersion": agreed, "capabilities": {"tools": {}}})
            if "id" not in body:
                return httpx.Response(202)
            return _reply(request, {"tools": []})

        client = _client(handler)
        transport, handshake = await connect_streamable(_config(), client=client)
        expected = answers or "2025-11-25"
        assert handshake.protocol_version == expected
        assert await transport.request("tools/list") == {"tools": []}
        assert sent[-1] == ("tools/list", expected)
        await client.aclose()

    @pytest.mark.parametrize("refuses", [True, False])
    async def test_a_server_that_names_only_handshake_revisions_gets_the_handshake(
        self, refuses: bool
    ) -> None:
        """It knows ``server/discover``, and says there what it speaks."""
        methods: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = _json_body(request)
            methods.append(str(body.get("method")))
            if methods[-1] == "server/discover" and refuses:
                error = {"code": -32022, "message": "no", "data": {"supported": ["2025-03-26"]}}
                return httpx.Response(
                    400, json={"jsonrpc": "2.0", "id": body["id"], "error": error}
                )
            if methods[-1] == "server/discover":
                return _reply(request, {"supportedVersions": ["2025-03-26"], "capabilities": {}})
            if methods[-1] == "initialize":
                return _reply(request, {"protocolVersion": "2025-03-26", "capabilities": {}})
            return httpx.Response(202)

        client = _client(handler)
        transport, handshake = await connect_streamable(_config(), client=client)
        assert methods == ["server/discover", "initialize", "notifications/initialized"]
        assert handshake.protocol_version == "2025-03-26"
        assert not transport.stateless
        await client.aclose()

    def test_the_stateless_revision_is_never_offered_in_the_handshake(self) -> None:
        assert PREFERRED_PROTOCOL_VERSION not in HANDSHAKE_PROTOCOL_VERSIONS
        assert initialize_params()["protocolVersion"] == HANDSHAKE_PROTOCOL_VERSIONS[0]

    def test_a_refusal_names_every_revision_the_platform_implements(self) -> None:
        with pytest.raises(ProtocolError) as raised:
            negotiate_version(["1999-01-01"])
        for version in (*SUPPORTED_PROTOCOL_VERSIONS, *HANDSHAKE_PROTOCOL_VERSIONS):
            assert version in str(raised.value)

    @pytest.mark.parametrize("answers", ["2026-07-28", "1999-01-01", ""])
    async def test_a_revision_without_a_known_handshake_is_refused(self, answers: str) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _json_body(request).get("method") != "initialize":
                return httpx.Response(400, text="Bad Request: no session")
            return _reply(request, {"protocolVersion": answers, "capabilities": {}})

        client = _client(handler)
        with pytest.raises(ProtocolError):
            await connect_streamable(_config(), client=client)
        await client.aclose()

    async def test_an_unsupported_version_is_retried_once_with_one_it_offers(self) -> None:
        """The list the server sends is the only thing that makes the retry
        supported rather than a guess."""
        attempted: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = _json_body(request)
            if body.get("method") == "server/discover":
                version = str(
                    (body.get("params") or {})
                    .get("_meta", {})
                    .get("io.modelcontextprotocol/protocolVersion", "")
                )
                attempted.append(version)
                if version == "2026-07-28":
                    return httpx.Response(
                        400,
                        json={
                            "jsonrpc": "2.0",
                            "id": body["id"],
                            "error": {
                                "code": -32022,
                                "message": "unsupported",
                                "data": {"supported": ["2025-11-25"]},
                            },
                        },
                        headers={"content-type": "application/json"},
                    )
                return _reply(
                    request,
                    {
                        "supportedVersions": ["2025-11-25"],
                        "capabilities": {"tools": {}},
                        "_meta": {
                            "io.modelcontextprotocol/serverInfo": {
                                "name": "modern",
                                "version": "1",
                            }
                        },
                    },
                )
            return httpx.Response(202, content=b"")

        client = _client(handler)
        transport, handshake = await connect_streamable(_config(), client=client)
        assert attempted == ["2026-07-28", "2025-11-25"]
        assert handshake.protocol_version == "2025-11-25"
        assert transport.stateless
        await client.aclose()

    async def test_a_modern_refusal_is_not_answered_with_a_handshake(self) -> None:
        """A server that has removed ``initialize`` must not be asked for one."""

        def handler(request: httpx.Request) -> httpx.Response:
            body = _json_body(request)
            return httpx.Response(
                400,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "error": {"code": -32021, "message": "missing client capability"},
                },
                headers={"content-type": "application/json"},
            )

        client = _client(handler)
        with pytest.raises(TransportError):
            await connect_streamable(_config(), client=client)
        await client.aclose()


class TestAnHttpSseOnlyServer:
    """A server that offers only the 2024-11-05 HTTP+SSE transport is refused by name."""

    @pytest.mark.parametrize(
        ("status", "kind"), [(404, "unreachable"), (405, "protocol_incompatible")]
    )
    async def test_an_address_refusing_every_post_names_streamable_http(
        self, status: int, kind: str
    ) -> None:
        """Its stream's address answers a POST with 405 or 404, and no stream is opened."""
        methods: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            methods.append(request.method)
            return httpx.Response(status, content=b"Method Not Allowed")

        client = _client(handler)
        with pytest.raises(TransportError) as raised:
            await connect_streamable(_config(), client=client)
        assert str(raised.value) == NOT_STREAMABLE_HTTP.format(status=status)
        assert "Streamable HTTP" in str(raised.value)
        assert (raised.value.status, raised.value.kind) == (status, kind)
        assert methods == ["POST", "POST"]
        await client.aclose()


class TestHandshake:
    """The handshake era's own negotiation."""

    async def test_a_server_sharing_no_revision_is_refused(self) -> None:
        """Continuing would fail later in a way that reads like our bug."""
        client = _client(lambda request: _reply(request, {"supportedVersions": ["1999-01-01"]}))
        with pytest.raises((TransportError, JsonRpcError, ProtocolError)):
            await connect_streamable(
                _config(policy=lambda: EgressPolicy(allow_private=True)), client=client
            )
        await client.aclose()


class _CountingStream(httpx.AsyncByteStream):
    """A body that records how much of itself the platform was willing to read."""

    def __init__(self, chunk: bytes, count: int) -> None:
        self._chunk = chunk
        self._count = count
        self.pulled = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(self._count):
            self.pulled += 1
            yield self._chunk

    async def aclose(self) -> None:
        """Nothing to release; the bytes are in memory already."""


class _HeldOpenStream(httpx.AsyncByteStream):
    """An SSE body whose second half waits for the client to answer the first."""

    def __init__(self, opening: bytes, closing: bytes, released: asyncio.Event) -> None:
        self._opening = opening
        self._closing = closing
        self._released = released

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._opening
        await self._released.wait()
        yield self._closing

    async def aclose(self) -> None:
        """Nothing to release; the frames are in memory already."""


def _frame(payload: Any) -> bytes:
    return b"data: " + json.dumps(payload).encode() + b"\n\n"


class TestWhatTheTransportIsWillingToRead:
    """The limit has to bound allocation, and the stream has to stay interactive."""

    async def test_an_oversized_reply_is_refused_while_it_is_still_arriving(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Stopping at the cap, not at the end and then comparing lengths."""
        monkeypatch.setattr(transports, "MAX_RESPONSE_BYTES", 1024)
        stream = _CountingStream(b"x" * 256, 64)
        client = _client(
            lambda request: httpx.Response(
                200, headers={"content-type": "application/json"}, stream=stream
            )
        )
        transport = StreamableHttpTransport(_config(), client, owns_client=True)
        with pytest.raises(MessageTooLarge):
            await transport.request("tools/list")
        assert stream.pulled < 64, "the whole body was read before the limit applied"
        await client.aclose()

    async def test_a_server_request_is_answered_before_the_stream_finishes(self) -> None:
        """The deadlock: the client waits for the body, the server for the answer."""
        released = asyncio.Event()
        answers: list[bytes] = []

        class _AnswerStream(httpx.AsyncByteStream):
            """The 202's body, which records that it was released."""

            def __init__(self) -> None:
                self.closed = False

            async def __aiter__(self) -> AsyncIterator[bytes]:
                yield b""

            async def aclose(self) -> None:
                self.closed = True

        answer_stream = _AnswerStream()

        def handler(request: httpx.Request) -> httpx.Response:
            message = json.loads(request.content or b"{}")
            if "method" not in message:
                # The client's answer to the server's own request.
                answers.append(request.content)
                released.set()
                return httpx.Response(202, stream=answer_stream)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_HeldOpenStream(
                    _frame({"jsonrpc": "2.0", "id": 77, "method": "roots/list"}),
                    _frame({"jsonrpc": "2.0", "id": message.get("id"), "result": {"ok": True}}),
                    released,
                ),
            )

        client = _client(handler)
        transport = StreamableHttpTransport(_config(), client, owns_client=True)
        # The handshake era is the one where a server may ask a question
        # mid-reply; the stateless revision forbids it and answers with an
        # input-required result instead of expecting an answer.
        transport.stateless = False
        result = await asyncio.wait_for(transport.request("tools/list"), timeout=5)
        assert result == {"ok": True}
        assert answers, "the server's request was never answered"
        # The answer's own reply is a body like any other: leaving it unread
        # hands a live connection back to the pool on every question the
        # server asks.
        assert answer_stream.closed, "the answer's response was never released"
        await client.aclose()


class _KeptAlive(httpx.AsyncByteStream):
    """A body that sends ``opening`` and then keeps the stream alive forever."""

    def __init__(self, opening: bytes = b"", *, filler: bytes = b": keep-alive\n\n") -> None:
        self._opening = opening
        self._filler = filler
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self._opening:
            yield self._opening
        while True:
            await asyncio.sleep(0.01)
            yield self._filler

    async def aclose(self) -> None:
        """Record that the platform let go of the stream."""
        self.closed = True


class TestTheCallDeadline:
    """A call ends at its answer, and in any case at the request timeout."""

    async def test_a_streamed_answer_is_returned_while_the_stream_stays_open(self) -> None:
        """Reading on after the answer waited for a close the server never sends."""
        streams: list[_KeptAlive] = []

        def handler(request: httpx.Request) -> httpx.Response:
            answer = {"jsonrpc": "2.0", "id": _json_body(request)["id"], "result": {"ok": True}}
            streams.append(_KeptAlive(_frame(answer)))
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, stream=streams[-1]
            )

        client = _client(handler)
        transport = StreamableHttpTransport(_config(), client, owns_client=True)
        assert await asyncio.wait_for(transport.request("tools/call"), timeout=5) == {"ok": True}
        assert streams[0].closed, "the answered stream was not released"
        await client.aclose()

    @pytest.mark.parametrize("shape", ["sse-keep-alive", "trickled-json"])
    async def test_a_reply_that_never_completes_ends_at_the_request_timeout(
        self, shape: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Comments every few milliseconds, or a body a byte at a time."""
        stream = (
            _KeptAlive()
            if shape == "sse-keep-alive"
            else _KeptAlive(b'{"jsonrpc": "2.0", ', filler=b" ")
        )
        content_type = "text/event-stream" if shape == "sse-keep-alive" else "application/json"
        client = _client(
            lambda request: httpx.Response(
                200, headers={"content-type": content_type}, stream=stream
            )
        )
        monkeypatch.setattr(
            transports,
            "number_setting",
            lambda name: 0.05 if name == "mcp_request_timeout_s" else number_setting(name),
        )
        transport = StreamableHttpTransport(_config(), client, owns_client=True)
        with pytest.raises(TransportError) as raised:
            await asyncio.wait_for(transport.request("tools/call"), timeout=5)
        assert raised.value.kind == "unreachable"
        assert stream.closed
        await client.aclose()


def _serve_ok(served: list[int]) -> HTTPServer:
    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            served.append(int(self.server.server_address[1]))
            payload = json.dumps(
                {"jsonrpc": "2.0", "id": body.get("id"), "result": {"ok": True}}
            ).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    class _Server(socketserver.ThreadingMixIn, HTTPServer):
        daemon_threads = True

    server = _Server(("127.0.0.1", 0), _Handler)
    # A short poll, so shutdown() does not wait out serve_forever's default 0.5 s.
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    return server


class TestAddressPinning:
    """The dial goes where the check went, not to a second resolver answer."""

    async def test_a_checked_name_is_dialled_at_the_address_it_was_checked_at(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A name is looked up to check it, and then dialled at what was checked."""
        served: list[int] = []
        checked = _serve_ok(served)

        lookups = {"n": 0}
        real_getaddrinfo = socket.getaddrinfo

        def fake_getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
            if host != "rebind.test":
                return real_getaddrinfo(host, port, *args, **kwargs)
            lookups["n"] += 1
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    ("127.0.0.1", checked.server_port),
                )
            ]

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

        config = _config(
            endpoint=normalize_url(f"http://rebind.test:{checked.server_port}/mcp"),
            policy=lambda: EgressPolicy(allow_private=True, allow_plain_http=True),
        )
        client = build_client()
        transport = StreamableHttpTransport(config, client, owns_client=True)
        try:
            assert await transport.request("tools/list") == {"ok": True}
        finally:
            await client.aclose()
            checked.shutdown()
            checked.server_close()
        assert lookups["n"] == 1, "the dial resolved the name again"
        assert served == [checked.server_port], "the request did not reach the checked server"

    async def test_the_backend_dials_the_pinned_address(self) -> None:
        """The mechanism, without a socket: a checked name keeps its answer."""
        from cloud_agent.outbound.addresses import (
            UncheckedTarget,
            check_addresses,
            dial_spellings,
            pinned_addresses,
        )
        from cloud_agent.outbound.pinned_dial import _PinnedNetworkBackend

        check_addresses("mcp.example.com", ["198.51.100.7"], EgressPolicy(allow_private=True))
        assert pinned_addresses("mcp.example.com") == ("198.51.100.7",)
        # The dialler asks in the encoded spelling, so the pin has to be found
        # under both: a miss is a second lookup, which is the bug.
        check_addresses("münchen.example", ["198.51.100.9"], EgressPolicy(allow_private=True))
        assert len(dial_spellings("münchen.example")) == 2
        for spelling in dial_spellings("münchen.example"):
            assert pinned_addresses(spelling) == ("198.51.100.9",)

        dialled: list[tuple[str, int]] = []
        unreachable = {"::1"}

        class _Inner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(
                self,
                host: str,
                port: int,
                timeout: float | None = None,
                local_address: str | None = None,
                socket_options: Any = None,
            ) -> Any:
                dialled.append((host, port))
                if host in unreachable:
                    raise OSError("no route to host")
                return None

            async def connect_unix_socket(
                self, path: str, timeout: float | None = None, socket_options: Any = None
            ) -> Any:
                return None

            async def sleep(self, seconds: float) -> None:
                pass

        backend = _PinnedNetworkBackend(_Inner())
        await backend.connect_tcp("mcp.example.com", 443)
        # A dual-stack name whose first address has no route still has the
        # second one, and the same check approved it.
        check_addresses("dual.example", ["::1", "198.51.100.8"], EgressPolicy(allow_private=True))
        await backend.connect_tcp("dual.example", 443)
        assert dialled == [("198.51.100.7", 443), ("::1", 443), ("198.51.100.8", 443)]
        # A name nothing checked is refused rather than resolved: a fallback to
        # the resolver is the lookup the pin exists to remove, and doing it
        # quietly at the socket is indistinguishable from never checking.
        with pytest.raises(UncheckedTarget):
            await backend.connect_tcp("never-checked.example.com", 443)
        assert dialled == [("198.51.100.7", 443), ("::1", 443), ("198.51.100.8", 443)]

    async def test_a_unicode_name_is_dialled_at_the_address_checked_for_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The check spells the name one way and the dialler another."""
        from cloud_agent.outbound.pinned_dial import _PinnedNetworkBackend

        real_getaddrinfo = socket.getaddrinfo

        def fake_getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
            if host not in ("münchen.test", "xn--mnchen-3ya.test"):
                return real_getaddrinfo(host, port, *args, **kwargs)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
        await guard_target("https://münchen.test:9/mcp", EgressPolicy(allow_private=True))

        dialled: list[str] = []

        class _Inner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(
                self,
                host: str,
                port: int,
                timeout: float | None = None,
                local_address: str | None = None,
                socket_options: Any = None,
            ) -> Any:
                dialled.append(host)
                return None

            async def connect_unix_socket(
                self, path: str, timeout: float | None = None, socket_options: Any = None
            ) -> Any:
                return None

            async def sleep(self, seconds: float) -> None:
                pass

        backend = _PinnedNetworkBackend(_Inner())
        # What httpcore asks for, which is the encoded spelling.
        await backend.connect_tcp("xn--mnchen-3ya.test", 9)
        assert dialled == ["127.0.0.1"]

    async def test_a_read_timeout_arrives_as_a_transport_error(self) -> None:
        """A failure while reading is the class of event callers already handle."""

        class _Stalling(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                yield b'{"jsonrpc": "2.0", '
                raise httpx.ReadTimeout("the server stopped talking")

            async def aclose(self) -> None:
                pass

        client = _client(
            lambda request: httpx.Response(
                200, headers={"content-type": "application/json"}, stream=_Stalling()
            )
        )
        transport = StreamableHttpTransport(_config(), client, owns_client=True)
        with pytest.raises(TransportError) as raised:
            await transport.request("tools/list")
        assert raised.value.kind == "unreachable"
        await client.aclose()

    async def test_the_addresses_tried_share_one_connect_budget(self) -> None:
        """Three addresses are not three timeouts."""
        from cloud_agent.outbound.addresses import check_addresses
        from cloud_agent.outbound.pinned_dial import _PinnedNetworkBackend

        seen: list[float | None] = []

        class _Burning(httpcore.AsyncNetworkBackend):
            async def connect_tcp(
                self,
                host: str,
                port: int,
                timeout: float | None = None,
                local_address: str | None = None,
                socket_options: Any = None,
            ) -> Any:
                seen.append(timeout)
                await asyncio.sleep(timeout or 0)
                raise OSError("no route to host")

            async def connect_unix_socket(
                self, path: str, timeout: float | None = None, socket_options: Any = None
            ) -> Any:
                return None

            async def sleep(self, seconds: float) -> None:
                pass

        check_addresses(
            "budget.example",
            ["198.51.100.1", "198.51.100.2", "198.51.100.3"],
            EgressPolicy(allow_private=True),
        )
        backend = _PinnedNetworkBackend(_Burning())
        with pytest.raises(OSError):
            await backend.connect_tcp("budget.example", 443, timeout=0.05)
        # The first attempt spends the budget; the rest are not given a fresh
        # one, so they are not made at all.
        assert len(seen) == 1, f"each address got its own timeout: {seen}"

    async def test_the_fass_name_is_pinned_under_the_spelling_that_is_dialled(self) -> None:
        """``str.encode("idna")`` is not what this stack dials."""
        from cloud_agent.outbound.addresses import (
            check_addresses,
            dial_spellings,
            pinned_addresses,
        )
        from cloud_agent.outbound.pinned_dial import _PinnedNetworkBackend

        check_addresses("faß.example", ["198.51.100.4"], EgressPolicy(allow_private=True))
        assert "xn--fa-hia.example" in dial_spellings("faß.example")
        assert pinned_addresses("xn--fa-hia.example") == ("198.51.100.4",)

        dialled: list[str] = []

        class _Inner(httpcore.AsyncNetworkBackend):
            async def connect_tcp(
                self,
                host: str,
                port: int,
                timeout: float | None = None,
                local_address: str | None = None,
                socket_options: Any = None,
            ) -> Any:
                dialled.append(host)
                return None

            async def connect_unix_socket(
                self, path: str, timeout: float | None = None, socket_options: Any = None
            ) -> Any:
                return None

            async def sleep(self, seconds: float) -> None:
                pass

        await _PinnedNetworkBackend(_Inner()).connect_tcp("xn--fa-hia.example", 443)
        assert dialled == ["198.51.100.4"]

    async def test_terminating_a_session_checks_the_address_and_the_body(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The DELETE is the dial most likely to arrive without a pin."""
        from cloud_agent.mcp import transports as transports_module

        dialled: list[str] = []
        body = _CountingStream(b"x" * 256, 64)

        def handler(request: httpx.Request) -> httpx.Response:
            dialled.append(request.method)
            return httpx.Response(200, headers={"content-type": "application/json"}, stream=body)

        client = _client(handler)
        # The default policy refuses loopback, so nothing may be sent: the
        # check has to come before the DELETE, not after it.
        refused = StreamableHttpTransport(
            _config(session_id="sess-1", policy=EgressPolicy), client, owns_client=True
        )
        refused.stateless = False
        await refused.terminate()
        assert dialled == [], "an unchecked target was dialled"

        monkeypatch.setattr(transports_module, "MAX_RESPONSE_BYTES", 1024)
        checked = StreamableHttpTransport(_config(session_id="sess-1"), client, owns_client=True)
        checked.stateless = False
        await checked.terminate()
        assert dialled == ["DELETE"]
        # The reply is bounded like every other body: the DELETE is best-effort,
        # which is a reason to stop reading, not a reason to read it all.
        assert body.pulled < 64, "the DELETE's reply was read before the limit applied"
        await client.aclose()

    async def test_the_resolver_is_asked_for_the_name_that_will_be_dialled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Resolve, check and dial have to name one host."""
        served: list[int] = []
        server = _serve_ok(served)

        asked: list[str] = []
        real_getaddrinfo = socket.getaddrinfo

        def fake_getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
            if host == "xn--fa-hia.example":
                asked.append(host)
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
            if host in ("faß.example", "fass.example"):
                asked.append(host)
                raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
            return real_getaddrinfo(host, port, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
        config = _config(
            endpoint=normalize_url(f"http://faß.example:{server.server_port}/mcp"),
            policy=lambda: EgressPolicy(allow_private=True, allow_plain_http=True),
        )
        client = build_client()
        transport = StreamableHttpTransport(config, client, owns_client=True)
        try:
            assert await transport.request("tools/list") == {"ok": True}
        finally:
            await client.aclose()
            server.shutdown()
            server.server_close()
        assert asked == ["xn--fa-hia.example"], f"the resolver was asked about {asked}"
        assert served == [server.server_port]

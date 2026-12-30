"""Regressions for credential routing and retained upstream response bounds."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from tests.support.storage import partial_storage

from cloud_agent.api import mcp_authorization
from cloud_agent.application.integrations import mcp_connection_inputs
from cloud_agent.domain.errors import Refused
from cloud_agent.mcp import (
    catalog,
    host,
    oauth,
    oauth_authorization,
    protocol,
    refresh,
    registry,
    sse,
    transports,
)
from cloud_agent.mcp.jsonrpc import decode
from cloud_agent.mcp.models import AuthKind, AuthProfile, HeaderAuth
from cloud_agent.mcp.transports import RemoteTransportConfig, TransportError
from cloud_agent.outbound.addresses import (
    EgressPolicy,
    EndpointRejected,
    normalize_url,
)
from cloud_agent.relays.mcp import relay as mcp_relay


def _config(**overrides: Any) -> RemoteTransportConfig:
    settings = {
        "endpoint": normalize_url("https://127.0.0.1:9/sse"),
        "auth": AuthProfile(kind=AuthKind.STATIC),
        "policy": lambda: EgressPolicy(allow_private=True),
        "secret": "synthetic-credential",
    }
    settings.update(overrides)
    return RemoteTransportConfig(**settings)


def _response(request_id: str, value: Any) -> Any:
    return decode(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": value}))[0]


class _UnconsumedBody(httpx.AsyncByteStream):
    """Record whether rejection happens before the upstream body is pulled."""

    def __init__(self) -> None:
        self.pulled = False
        self.closed = False

    async def __aiter__(self):
        self.pulled = True
        raise AssertionError("a compressed response must be rejected before reading its body")
        yield b""  # pragma: no cover

    async def aclose(self) -> None:
        self.closed = True


def _compressed_reply(body: _UnconsumedBody, content_type: str = "application/json"):
    return httpx.Response(
        200, headers={"content-encoding": "gzip", "content-type": content_type}, stream=body
    )


def test_sse_bounds_one_event_across_many_short_complete_lines():
    decoder = sse.SseDecoder(max_event_bytes=100)
    for _ in range(3):
        assert decoder.feed(b"data: " + b"x" * 32 + b"\n") == []
    with pytest.raises(sse.SseTooLarge, match="event is larger"):
        decoder.feed(b"data: " + b"x" * 32 + b"\n")
    assert sum(len(value) for value in decoder._data) == 96


def test_sse_counts_fields_and_resets_the_event_bound():
    decoder = sse.SseDecoder(max_event_bytes=32)
    decoder.feed(b"id: 1234\nevent: response\n")
    with pytest.raises(sse.SseTooLarge, match="event is larger"):
        decoder.feed(b"data: " + b"x" * 24 + b"\n")
    decoder = sse.SseDecoder(max_event_bytes=32)
    for _ in range(20):
        assert decoder.feed(b"data: 12345678901234567890\n\n")[0].data == "12345678901234567890"
        assert decoder.feed(b": keepalive\n") == []


def test_sse_bounds_complete_lines_as_well_as_unfinished_tails():
    decoder = sse.SseDecoder(max_event_bytes=16)
    assert decoder.feed(b"data: " + b"x" * 9) == []
    with pytest.raises(sse.SseTooLarge, match="line longer"):
        decoder.feed(b"x" * 8 + b"\n\n")
    decoder = sse.SseDecoder(max_event_bytes=16)
    assert decoder.feed(b"data: " + b"x" * 10) == []
    with pytest.raises(sse.SseTooLarge, match="line longer"):
        decoder.feed(b"x" * 10)


def test_sse_refuses_a_chunk_larger_than_one_event_even_of_short_events():
    with pytest.raises(sse.SseTooLarge, match="chunk is larger"):
        sse.SseDecoder(max_event_bytes=32).feed(b"data: a\n\n" * 4)


@pytest.mark.parametrize("text", ["café", "👩🏽‍💻"])
def test_sse_preserves_utf8_at_every_possible_chunk_split(text):
    frame = ("data: " + json.dumps({"text": text}, ensure_ascii=False) + "\r\n\r\n").encode()
    for split in range(1, len(frame)):
        decoder = sse.SseDecoder()
        events = decoder.feed(frame[:split]) + decoder.feed(frame[split:]) + decoder.close()
        assert [event.json() for event in events] == [{"text": text}]


def test_sse_flushes_an_incomplete_utf8_character_once_on_close():
    decoder = sse.SseDecoder()
    assert decoder.feed(b"data: caf\xc3") == []
    assert decoder.close()[0].data == "caf�"


@pytest.mark.parametrize("value, expected", [("00050", 50), ("2147483647", 2147483647)])
def test_sse_preserves_bounded_ascii_retry_delays(value, expected):
    events = sse.SseDecoder().feed(f"retry: {value}\ndata: ready\n\n".encode())
    assert events[0].retry == expected


@pytest.mark.parametrize("value", ["١٢٣", "-1", "1.5", ""])
def test_sse_ignores_malformed_retry_fields_without_replacing_valid_delay(value):
    decoder = sse.SseDecoder()
    assert decoder.feed(b"retry: 1500\n") == []
    events = decoder.feed(f"retry: {value}\ndata: ready\n\n".encode())
    assert events[0].retry == 1500


@pytest.mark.parametrize(
    "value, terminated",
    [(b"9" * 5000, True), (b"2147483648", True), (b"9" * 5000, False)],
    ids=["many-digits", "over-max", "many-digits-at-close"],
)
def test_sse_rejects_oversized_retry_values_with_a_bounded_typed_error(value, terminated):
    decoder = sse.SseDecoder()
    frame = b"retry: " + value
    with pytest.raises(sse.SseError, match="retry delay beyond") as raised:
        if terminated:
            decoder.feed(frame + b"\n")
        else:
            assert decoder.feed(frame) == []
            decoder.close()
    assert len(str(raised.value)) < 100


@pytest.mark.parametrize("name", ["Host", "Cookie", "X-Forwarded-For"])
def test_owner_api_rejects_forbidden_static_credential_headers(name):
    with pytest.raises(Refused) as raised:
        mcp_connection_inputs.build_auth("static", name, "")
    assert raised.value.kind == "invalid"


@pytest.mark.parametrize("name", ["Host", "X-Forwarded-For"])
def test_dispatch_rejects_forbidden_headers_in_existing_static_profiles(name):
    profile = AuthProfile(kind=AuthKind.STATIC, header=HeaderAuth(name, ""))
    with pytest.raises(EndpointRejected):
        profile.header.render("synthetic")
    with pytest.raises(TransportError, match="reserved or forwarding"):
        transports.build_headers(_config(auth=profile), body=True)


@pytest.mark.asyncio
async def test_resolving_an_existing_forbidden_profile_holds_its_credential(monkeypatch):
    row = {
        "id": 1,
        "user_id": "owner",
        "label": "example",
        "transport": "streamable-http",
        "location": "remote",
        "url": "https://127.0.0.1:9/mcp",
        "auth_kind": "static",
        "auth_config": {"header_name": "Host", "scheme": ""},
        "access_token_ciphertext": "synthetic-ciphertext",
    }
    cipher = SimpleNamespace(decrypt=lambda _: "synthetic")
    monkeypatch.setattr(registry, "mcp_cipher", lambda: cipher)
    resolved = await registry.resolve_connection(AsyncMock(), row=row, load_snapshot=False)
    assert not resolved.usable
    assert resolved.credential == {}


@pytest.mark.asyncio
async def test_static_secret_with_line_break_is_rejected_before_storage():
    mcp = AsyncMock()
    with pytest.raises(Refused) as raised:
        await mcp_connection_inputs.store_static_secret(
            partial_storage(mcp=mcp),
            row={"id": 1, "authorization_epoch": 1},
            secret="synthetic\r\nHost: internal.example",
            header_name="Authorization",
            header_scheme="Bearer",
            replaces_identity=True,
        )
    assert raised.value.kind == "invalid"
    mcp.set_mcp_credential.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", ["event", "complete_line", "eof_event", "stream", "retry"])
async def test_an_sse_limit_ends_a_call_that_is_not_sent_again(monkeypatch, limit):
    if limit == "retry":
        body = b"retry: " + b"9" * 5000 + b"\n"
    elif limit == "complete_line":
        monkeypatch.setattr(transports, "MAX_RESPONSE_BYTES", 32)
        body = b":" + b"x" * 33 + b"\n"
    elif limit == "stream":
        monkeypatch.setattr(transports, "MAX_RESPONSE_BYTES", 32)
        body = b": keep-alive\n" * 6
    else:
        monkeypatch.setattr(transports, "MAX_RESPONSE_BYTES", 32)
        body = b"data: " + b"x" * 32
        if limit == "event":
            body = (b"data: " + b"x" * 16 + b"\n") * 2
    replies = []

    def handler(_):
        reply = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
        replies.append(reply)
        return reply

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        transport = transports.StreamableHttpTransport(_config(), http, owns_client=True)
        session = host.Session(
            key=host.SessionKey(connection_id="1", member="job:1"),
            transport=transport,
            handshake=protocol.Handshake(protocol_version="2025-11-25"),
        )
        call = host.McpHost().call_tool(session, name="search")
        if limit in ("retry", "stream"):
            # What is on the stream before the answer does not say that the tool is done.
            with pytest.raises(host.HostError) as raised:
                await call
            told = str(raised.value)
            assert raised.value.kind == "protocol_incompatible"
            assert not session.reusable and http.is_closed
        else:
            told = (await call).content[0].text
            assert told.startswith("The tool ran, but its result is left out")
            assert session.reusable
        assert "x" * 16 not in told
        assert "9" * 16 not in told
        assert len(replies) == 1, "an oversized reply must not replay a possible external write"
        assert replies[0].is_closed


#: A binding with the state of its connection, as the credential's query returns it.
_LIVE_CONNECTION = {
    "connection_id": 1,
    "deleted_at": None,
    "connection_enabled": True,
    "connection_status": "active",
    "connection_config_revision": 1,
    "connection_authorization_epoch": 1,
    "connection_credential_version": 1,
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content_type, body",
    [
        ("application/json", b'{"jsonrpc":"2.0","id":"c1","error":"boom"}'),
        ("application/json", b'{"jsonrpc":"2.0","id":"c1","error":{"code":"nope"}}'),
        ("application/json", b'{"jsonrpc":"2.0","id":"c1","result":{"text":"\xff"}}'),
        ("text/event-stream", b"retry: " + b"9" * 11 + b"\n\n"),
    ],
    ids=["error-string", "error-code-text", "not-utf8", "sse-retry"],
)
async def test_a_malformed_reply_to_a_call_is_a_protocol_error(monkeypatch, content_type, body):
    """A reply the protocol layer cannot read still ends the dispatch it answered."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, headers={"content-type": content_type}, content=body)
        )
    ) as http:
        transport = transports.StreamableHttpTransport(_config(), http, owns_client=True)
        session = host.Session(
            key=host.SessionKey(connection_id="1", member="job:1"),
            transport=transport,
            handshake=protocol.Handshake(protocol_version="2025-11-25"),
        )
        authorized = SimpleNamespace(
            job_id="job",
            alias="example",
            attempt_id=1,
            lease_generation=1,
            residency_generation=None,
            connection_id=1,
            connection=SimpleNamespace(
                config_revision=1, authorization_epoch=1, credential_version=1
            ),
        )
        capability = SimpleNamespace(name="search")
        entry = (authorized, capability)
        monkeypatch.setattr(mcp_relay, "host_catalogue", AsyncMock(return_value={"tool": entry}))
        monkeypatch.setattr(mcp_relay, "refresh_catalogue_entry", AsyncMock(return_value=entry))
        monkeypatch.setattr(mcp_relay, "_refusal", lambda *_: None)
        monkeypatch.setattr(mcp_relay, "_host_session", AsyncMock(return_value=session))
        built = host.McpHost()
        monkeypatch.setattr(mcp_relay, "_host", lambda: built)
        store = SimpleNamespace(
            mcp=AsyncMock(),
            credential_queries=SimpleNamespace(
                resolve_model_credential=AsyncMock(
                    return_value={"job_id": "job", "mcp_bindings": [_LIVE_CONNECTION]}
                )
            ),
        )
        reply = await mcp_relay._host_call(
            {"params": {"name": "tool"}},
            request_id="request",
            identity={"attempt_id": 1, "lease_generation": 1},
            store=store,
            stateless=True,
        )
    assert "error" in reply
    store.credential_queries.resolve_model_credential.assert_awaited_once_with(
        job_id="job", attempt_id=1, lease_generation=1
    )
    if content_type == "text/event-stream":
        assert "invalid SSE event" in reply["error"]["message"]
        assert not session.reusable and http.is_closed


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["body", "post_stream"])
async def test_compressed_responses_are_refused_before_any_body_is_pulled(reader):
    body = _UnconsumedBody()
    response = _compressed_reply(body, "text/event-stream")
    async with httpx.AsyncClient() as http:
        transport = transports.StreamableHttpTransport(_config(), http)
        with pytest.raises((TransportError, httpx.DecodingError), match="compressed response"):
            if reader == "body":
                await transports.read_bounded(response)
            else:
                await transport._drain_sse(response, expect_key="c1", poster=AsyncMock())
    assert not body.pulled
    if reader == "body":
        # read_bounded releases the reply it refuses; a stream's caller owns that close.
        assert body.closed
    await response.aclose()


@pytest.mark.asyncio
async def test_metadata_negotiates_identity_and_rejects_a_compressed_reply():
    body = _UnconsumedBody()
    seen = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: seen.append(request) or _compressed_reply(body)
        )
    ) as http:
        with pytest.raises(TransportError, match="compressed response"):
            await transports.fetch_metadata(
                "https://127.0.0.1:9/metadata",
                policy=EgressPolicy(allow_private=True),
                client=http,
            )
    assert seen[0].headers["accept-encoding"] == "identity"
    assert not body.pulled


@pytest.mark.asyncio
async def test_metadata_on_a_name_that_does_not_resolve_is_a_transport_error(monkeypatch):
    """Discovery reports it as unreachable, as the MCP transport does, not as a 500."""
    import socket

    def unresolvable(*_args: Any, **_kwargs: Any) -> Any:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", unresolvable)
    with pytest.raises(TransportError, match="could not be resolved"):
        await transports.fetch_metadata(
            "https://mcp.example.invalid/.well-known/oauth-protected-resource",
            policy=EgressPolicy(),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["registration", "token", "refresh"])
async def test_oauth_posts_negotiate_identity_and_refuse_compression(monkeypatch, operation):
    body = _UnconsumedBody()
    seen = []
    original_client = httpx.AsyncClient

    def factory(**kwargs):
        kwargs.pop("transport", None)
        return original_client(
            transport=httpx.MockTransport(
                lambda request: seen.append(request) or _compressed_reply(body)
            ),
            **kwargs,
        )

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    policy = EgressPolicy(allow_private=True)
    token_request = oauth.TokenRequest(
        url="https://127.0.0.1:9/token",
        data={"grant_type": "authorization_code", "code": "synthetic"},
        client=oauth.ClientIdentity(client_id="client", registration="preregistered"),
    )
    with pytest.raises(
        (HTTPException, Refused, TransportError, refresh.RefreshRefused),
        match="compressed response",
    ):
        if operation == "registration":
            await oauth_authorization.post_json(token_request.url, {}, policy=policy)
        elif operation == "token":
            await mcp_authorization._post_form(token_request, policy=policy)
        else:
            await refresh._post(token_request, policy=policy)
    assert seen[0].headers["accept-encoding"] == "identity"
    assert not body.pulled and body.closed


@pytest.mark.asyncio
async def test_registry_pages_negotiate_identity_and_refuse_compression():
    body = _UnconsumedBody()
    seen = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: seen.append(request) or _compressed_reply(body)
        )
    ) as http:
        with pytest.raises(httpx.DecodingError, match="compressed response"):
            await catalog.fetch_catalog(http)
    assert seen[0].headers["accept-encoding"] == "identity"
    assert not body.pulled and body.closed

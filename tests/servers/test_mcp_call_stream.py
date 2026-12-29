"""A slow tool call keeps its request alive, and ends with it."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_mcp_relay_host import (
    FakeStore,
    StubHost,
    _auth,
    _rpc,
    _secrets as _secrets,
    store as store,
)

from cloud_agent.api.deps import get_storage
from cloud_agent.mcp import runtime as mcp_runtime
from cloud_agent.mcp.host import HostError, McpHost
from cloud_agent.mcp.jsonrpc import JsonRpcError
from cloud_agent.mcp.protocol import Handshake, ProtocolError
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.mcp.transports import TransportError
from cloud_agent.relays.mcp import relay as mcp_relay

pytestmark = pytest.mark.asyncio

_CALL = _rpc("tools/call", name="github__get_issue", arguments={"id": 7})


class SlowHost(StubHost):
    """An upstream whose tool answers when the test says so."""

    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.answer = asyncio.Event()
        self.cancelled = False

    async def call_tool(self, session, **kwargs):
        result = await super().call_tool(session, **kwargs)
        self.started.set()
        try:
            await self.answer.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return result


@pytest.fixture
def upstream(monkeypatch) -> SlowHost:
    host = SlowHost()
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", host)
    return host


@pytest.fixture
def app(store: FakeStore) -> FastAPI:
    app = FastAPI()
    app.include_router(mcp_relay.router)
    app.dependency_overrides[get_storage] = lambda: store
    return app


@pytest.fixture
async def client(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
        yield api


class Caller:
    """One raw ASGI request, whose caller can leave and whose answer is kept as sent."""

    def __init__(self, app: FastAPI) -> None:
        self.sent: list[dict] = []
        self.left = asyncio.Event()
        self._unread = [
            {"type": "http.request", "body": json.dumps(_CALL).encode(), "more_body": False}
        ]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/agent/mcp",
            "raw_path": b"/v1/agent/mcp",
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"authorization", _auth()["Authorization"].encode()),
                (b"content-type", b"application/json"),
                (b"accept", b"text/event-stream"),
            ],
        }
        self.request = asyncio.create_task(app(scope, self._receive, self._send))

    async def _receive(self):
        if self._unread:
            return self._unread.pop(0)
        await self.left.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message) -> None:
        self.sent.append(message)

    def frames(self) -> list[bytes]:
        return [item["body"] for item in self.sent if item.get("body")]


async def test_a_slow_call_sends_keepalives_then_one_result(app, upstream, monkeypatch):
    monkeypatch.setattr(mcp_relay, "_HOST_KEEPALIVE_S", 0.02)
    caller = Caller(app)
    await asyncio.wait_for(upstream.started.wait(), 30)
    async with asyncio.timeout(2):
        while len(caller.frames()) < 3:
            await asyncio.sleep(0.01)
    assert all(frame.startswith(b":") for frame in caller.frames())

    upstream.answer.set()
    await asyncio.wait_for(caller.request, 30)

    *_, last = caller.frames()
    assert last.startswith(b"event: message")
    payload = json.loads(last.split(b"data: ", 1)[1])
    assert payload["id"] == 1
    assert payload["result"]["content"][0]["text"] == "upstream says hi"
    assert sum(frame.startswith(b"event: message") for frame in caller.frames()) == 1
    assert len(upstream.called) == 1


async def test_a_caller_that_leaves_ends_its_streamed_call(app, upstream):
    caller = Caller(app)
    await asyncio.wait_for(upstream.started.wait(), 30)
    assert caller.frames() and caller.frames()[0].startswith(b":")
    caller.left.set()
    await asyncio.wait_for(caller.request, 2)
    assert upstream.cancelled
    assert len(upstream.called) == 1
    assert not any(frame.startswith(b"event: message") for frame in caller.frames())


@pytest.mark.parametrize(
    "accept,streamed",
    [
        ("application/json, text/event-stream", True),
        ("text/event-stream; q=0.5", True),
        ("application/json", False),
        ("text/event-stream; q=0", False),
    ],
)
async def test_a_call_is_answered_in_a_format_its_caller_accepts(
    client, upstream, accept, streamed
):
    upstream.answer.set()
    response = await client.post("/v1/agent/mcp", json=_CALL, headers={**_auth(), "Accept": accept})
    expected = "text/event-stream" if streamed else "application/json"
    assert response.headers["content-type"].startswith(expected)
    if streamed:
        assert response.content.startswith(b":")
        assert b'"id":1' in response.content
        assert b"upstream says hi" in response.content
    else:
        assert response.json()["id"] == 1


@pytest.mark.parametrize(
    "failure",
    [
        TransportError("upstream timed out"),
        JsonRpcError(-32603, "upstream failed"),
        ProtocolError("malformed upstream reply"),
    ],
)
async def test_an_upstream_failure_is_a_protocol_error_and_is_not_retried(
    client, monkeypatch, failure
):
    calls = []

    class BrokenTransport:
        async def request(self, method, params=None, **_kwargs):
            calls.append(method)
            raise failure

        async def terminate(self):
            pass

        async def aclose(self):
            pass

    async def connect(connection, *, secret):
        return BrokenTransport(), Handshake(protocol_version="2025-11-25")

    actual_host = McpHost()
    monkeypatch.setattr(actual_host, "_connect", connect)
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", actual_host)
    response = await client.post("/v1/agent/mcp", json=_CALL, headers=_auth())
    assert response.status_code == 200
    assert response.json()["error"]["message"] == str(failure)
    assert calls == ["tools/call"]


async def test_a_tool_denied_after_the_catalogue_was_read_is_not_called(
    client, store, upstream, monkeypatch
):
    """The catalogue leaves a denied tool out, but the rule can change before the call does."""
    refresh = mcp_relay.refresh_catalogue_entry

    async def denied_meanwhile(entry, identity, current_store):
        store.bindings[0]["rules"]["get_issue"]["policy"] = "deny"
        return await refresh(entry, identity, current_store)

    monkeypatch.setattr(mcp_relay, "refresh_catalogue_entry", denied_meanwhile)
    upstream.answer.set()
    response = await client.post("/v1/agent/mcp", json=_CALL, headers=_auth())
    assert "error" in response.json() and "result" not in response.json()
    assert upstream.called == []


@pytest.mark.parametrize(
    ("change", "secret", "refusal"),
    [
        ({"credential_version": 2}, "renewed", None),
        ({"capability_revision": 2}, "GitHub-secret", None),
        # Another sign-in, perhaps to another account: the call stays with the token of its own.
        ({"credential_version": 2, "oauth_generation": 1}, "GitHub-secret", None),
        ({"url": "http://127.0.0.1:10/mcp", "config_revision": 2}, None, "was changed"),
        ({"authorization_epoch": 2}, None, "was changed"),
        ({"enabled": False}, None, "right to use this connection ended"),
        ({"deleted_at": "2026-12-27"}, None, "right to use this connection ended"),
        ("turn", None, "right to use this connection ended"),
        ("database", None, "could not be read again"),
    ],
    ids=[
        "token",
        "tools",
        "sign-in",
        "address",
        "authorization",
        "disabled",
        "deleted",
        "turn",
        "database",
    ],
)
async def test_the_rest_of_a_long_answer_needs_the_right_to_the_server_as_it_is_now(
    client, store, monkeypatch, change, secret, refusal
):
    """Whatever changed while the tool ran; an old address or credential is not used again."""
    used = []

    class LongHost(StubHost):
        async def call_tool(self, session, **kwargs):
            if change == "turn":
                store.live = False
            elif change == "database":
                monkeypatch.setattr(
                    store, "get_mcp_connection", AsyncMock(side_effect=OSError("restarting"))
                )
            else:
                store.connections[7].update(change)
            if "credential_version" in change:
                store.connections[7]["access_token_ciphertext"] = mcp_cipher().encrypt("renewed")
            try:
                used.append(await kwargs["secret_in_force"]())
            except TransportError as exc:
                raise HostError(str(exc)) from exc
            return await super().call_tool(session, **kwargs)

    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", LongHost())
    reply = (await client.post("/v1/agent/mcp", json=_CALL, headers=_auth())).json()
    if refusal is None:
        assert used == [secret]
        assert reply["result"]["content"][0]["text"] == "upstream says hi"
    else:
        assert not used
        assert refusal in reply["error"]["message"]

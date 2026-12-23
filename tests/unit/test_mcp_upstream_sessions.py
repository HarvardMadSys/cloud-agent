"""What the host does when a server ends its session, pings, or checks the headers of a request."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from cloud_agent.mcp import host as host_module
from cloud_agent.mcp.host import HostError, McpHost, Session, SessionKey
from cloud_agent.mcp.models import (
    AuthProfile,
    ConnectionConfig,
    ExecutionLocation,
    McpConnection,
    Transport,
)
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.transports import connect_streamable

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.asyncio

_KEY = SessionKey(connection_id="1", member="job:1")
_CONNECTION = McpConnection(
    connection_id="1",
    user_id="u",
    label="Docs",
    config=ConnectionConfig(
        transport=Transport.STREAMABLE_HTTP,
        location=ExecutionLocation.REMOTE,
        url="https://127.0.0.1:9/mcp",
    ),
    auth=AuthProfile(),
)


def _reply(body: dict[str, Any], *, status: int = 200, headers: Any = None, **member: Any) -> Any:
    return httpx.Response(
        status, json={"jsonrpc": "2.0", "id": body.get("id"), **member}, headers=headers
    )


class SessionServer:
    """A 2025-06-18 server that keeps sessions, and answers 404 in one it has ended."""

    def __init__(self) -> None:
        self.live: set[str] = set()
        self.issued = 0
        #: The session of each tool call that ran.
        self.ran: list[str] = []
        self.refused = 0
        #: Set to answer a tool call in its own way.
        self.on_call: Callable[[dict[str, Any]], httpx.Response] | None = None
        self.accepts_sessions = True
        self.ends_after_opening = False

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        if request.method == "DELETE":
            return httpx.Response(204)
        body = json.loads(request.content)
        method = body["method"]
        if method == "server/discover":
            return _reply(body, error={"code": -32601, "message": "Method not found"})
        session = request.headers.get("mcp-session-id")
        if method == "initialize":
            assert session is None, "a new session is asked for without the old one's id"
            if not self.accepts_sessions:
                return _reply(body, error={"code": -32000, "message": "restarting"})
            self.issued += 1
            self.live.add(f"s{self.issued}")
            info = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {}}
            return _reply(body, headers={"mcp-session-id": f"s{self.issued}"}, result=info)
        if session not in self.live:
            self.refused += 1
            error = {"code": -32001, "message": "Session not found"}
            return httpx.Response(404, json={"jsonrpc": "2.0", "id": None, "error": error})
        if "id" not in body:
            if self.ends_after_opening:
                self.live.clear()
            return httpx.Response(202)
        self.ran.append(str(session))
        if self.on_call is not None:
            return self.on_call(body)
        return _reply(body, result={"content": [{"type": "text", "text": "ok"}]})


async def _open(monkeypatch: pytest.MonkeyPatch, server: Any) -> tuple[McpHost, Session]:
    async def connect(config: Any) -> Any:
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        return await connect_streamable(config, client=client)

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    built = McpHost(policy=EgressPolicy(allow_private=True))
    return built, await built.open(_CONNECTION, secret=None, key=_KEY)


async def test_a_call_in_a_session_the_server_ended_runs_in_a_new_one(monkeypatch):
    server = SessionServer()
    built, session = await _open(monkeypatch, server)
    await built.call_tool(session, name="t")
    server.live.clear()  # it restarted, or timed out the idle session

    outcome = await built.call_tool(session, name="t")

    assert outcome.content[0].text == "ok"
    assert (server.ran, server.refused) == (["s1", "s2"], 1)
    assert await built.open(_CONNECTION, secret=None, key=_KEY) is session
    await built.aclose()


async def test_calls_refused_together_share_one_new_session(monkeypatch):
    server = SessionServer()
    built, session = await _open(monkeypatch, server)
    server.live.clear()

    await asyncio.gather(*(built.call_tool(session, name="t") for _ in range(4)))

    assert server.ran == ["s2"] * 4
    await built.aclose()


async def test_a_call_is_sent_only_twice(monkeypatch):
    server = SessionServer()
    built, session = await _open(monkeypatch, server)
    server.live.clear()
    server.ends_after_opening = True

    with pytest.raises(HostError, match="the server ended this session"):
        await built.call_tool(session, name="t")

    assert (server.ran, server.refused, server.issued) == ([], 2, 2)
    assert not session.reusable
    await built.aclose()


async def test_a_404_that_answers_the_call_itself_is_not_sent_again(monkeypatch):
    """A server that puts 404 on its answer to a call has read the call, and may have run it."""
    server = SessionServer()
    server.on_call = lambda body: _reply(
        body, status=404, error={"code": -32000, "message": "no such record"}
    )
    built, session = await _open(monkeypatch, server)

    with pytest.raises(HostError, match="answered 404 to 'tools/call'"):
        await built.call_tool(session, name="t")

    assert (server.ran, server.issued) == (["s1"], 1)
    await built.aclose()


async def test_a_refused_new_session_leaves_the_next_call_to_connect_again(monkeypatch):
    server = SessionServer()
    built, session = await _open(monkeypatch, server)
    server.live.clear()
    server.accepts_sessions = False

    with pytest.raises(HostError, match="refused a new one: restarting"):
        await built.call_tool(session, name="t")

    server.accepts_sessions = True
    again = await built.open(_CONNECTION, secret=None, key=_KEY)
    assert again is not session
    assert (await built.call_tool(again, name="t")).content
    assert server.ran == ["s2"]
    await built.aclose()


async def test_a_404_without_a_session_is_not_sent_again(monkeypatch):
    calls: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["method"])
        if body["method"] == "tools/call":
            return httpx.Response(404)
        return _reply(body, result={"supportedVersions": ["2026-07-28"], "capabilities": {}})

    built, session = await _open(monkeypatch, server)
    with pytest.raises(HostError, match="no MCP endpoint at that address"):
        await built.call_tool(session, name="t")
    assert calls == ["server/discover", "tools/call"]
    await built.aclose()


async def test_a_ping_during_a_call_is_answered(monkeypatch):
    pongs: list[dict[str, Any]] = []
    upstream = SessionServer()

    def call(body: dict[str, Any]) -> httpx.Response:
        frames = [
            {"jsonrpc": "2.0", "id": "p1", "method": "ping"},
            {"jsonrpc": "2.0", "id": body["id"], "result": {"content": []}},
        ]
        content = b"".join(b"data: " + json.dumps(frame).encode() + b"\n\n" for frame in frames)
        return httpx.Response(200, content=content, headers={"content-type": "text/event-stream"})

    async def server(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        if "result" in body or "error" in body:
            pongs.append(body)
            return httpx.Response(202)
        return await upstream(request)

    upstream.on_call = call
    built, session = await _open(monkeypatch, server)
    await built.call_tool(session, name="t")
    assert pongs == [{"jsonrpc": "2.0", "id": "p1", "result": {}}]
    await built.aclose()


@pytest.mark.parametrize(
    ("name", "sent"),
    [
        ("get_weather", "get_weather"),
        ("查询天气", "=?base64?5p+l6K+i5aSp5rCU?="),
        ("trailing ", "=?base64?dHJhaWxpbmcg?="),
        ("=?base64?literal?=", "=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?="),
    ],
)
@pytest.mark.parametrize("surface", ["tool", "resource", "prompt"])
async def test_any_name_can_be_used_on_a_server_that_compares_it_with_the_header(
    monkeypatch, surface, name, sent
):
    """A 2026-07-28 server decodes ``Mcp-Name`` and refuses a request whose body names another."""
    headers: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "server/discover":
            return _reply(body, result={"supportedVersions": ["2026-07-28"], "capabilities": {}})
        header = request.headers["mcp-name"]
        headers.append(header)
        if header.startswith("=?base64?") and header.endswith("?="):
            header = base64.b64decode(header[9:-2]).decode()
        if header != (body["params"].get("name") or body["params"].get("uri")):
            return _reply(body, status=400, error={"code": -32020, "message": "Header mismatch"})
        return _reply(body, result={"content": [], "contents": [], "messages": []})

    built, session = await _open(monkeypatch, server)
    if surface == "tool":
        await built.call_tool(session, name=name)
    elif surface == "resource":
        await built.read_resource(session, uri=name)
    else:
        await built.get_prompt(session, name=name)
    assert headers == [sent]
    await built.aclose()

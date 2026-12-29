"""What the host does when a server ends its session, pings, or checks the headers of a request."""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest

from cloud_agent.mcp import host as host_module, transports
from cloud_agent.mcp.host import HostError, McpHost, Session, SessionKey
from cloud_agent.mcp.models import (
    AuthKind,
    AuthProfile,
    ConnectionConfig,
    ExecutionLocation,
    McpConnection,
    OAuthProfile,
    Transport,
)
from cloud_agent.mcp.transports import TransportError, connect_streamable
from cloud_agent.outbound.addresses import EgressPolicy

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


def _streamed(*messages: dict[str, Any], status: int = 200) -> httpx.Response:
    lines = (b"data: " + json.dumps(item, ensure_ascii=False).encode() for item in messages)
    return httpx.Response(
        status,
        content=b"".join(line + b"\n\n" for line in lines),
        headers={"content-type": "text/event-stream"},
    )


class SessionServer:
    """A server that keeps sessions, and answers 404 in one it has ended."""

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
        self.revision = "2025-06-18"

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        if request.method == "DELETE":
            self.live.discard(request.headers["mcp-session-id"])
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
            info = {"protocolVersion": self.revision, "capabilities": {}, "serverInfo": {}}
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
        # The reference servers name the session in every reply.
        echoed = {"mcp-session-id": str(session)}
        return _reply(body, headers=echoed, result={"content": [{"type": "text", "text": "ok"}]})


async def _open(
    monkeypatch: pytest.MonkeyPatch,
    server: Any,
    connection: McpConnection = _CONNECTION,
    secret: str | None = None,
) -> tuple[McpHost, Session]:
    async def connect(config: Any) -> Any:
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        return await connect_streamable(config, client=client)

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    built = McpHost(policy=lambda: EgressPolicy(allow_private=True))
    return built, await built.open(connection, secret=secret, key=_KEY)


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


async def _call_answered(built: McpHost, server: SessionServer, status: int | None) -> None:
    """One call in the session kept now, answered with ``status``, or as usual without one."""
    session = await built.open(_CONNECTION, secret=None, key=_KEY)
    if status is None:
        server.on_call = None
        assert (await built.call_tool(session, name="t")).content
        return
    server.on_call = lambda _body: httpx.Response(status, content=b"no")
    with pytest.raises(HostError):
        await built.call_tool(session, name="t")


@pytest.mark.parametrize(
    ("answers", "sessions"),
    [
        pytest.param([429, 429, 403, 413, None], ["s1"] * 5, id="refused-request"),
        pytest.param([500, None, 502, None], ["s1"] * 4, id="failed-now-and-then"),
        pytest.param([503, 503, None], ["s1", "s1", "s2"], id="failed-twice"),
        pytest.param([500, 429, 500, None], ["s1", "s1", "s1", "s2"], id="refused-between"),
        # What servers of the older SDKs say of a session they do not know.
        pytest.param([400, None], ["s1", "s2"], id="unknown-session"),
    ],
)
async def test_an_http_error_to_a_call_ends_the_session_only_if_it_may_be_lost(
    monkeypatch, answers, sessions
):
    """A session can hold a browser's page: a rate limit must not cost the agent that."""
    server = SessionServer()
    built, _ = await _open(monkeypatch, server)
    for status in answers:
        await _call_answered(built, server, status)
    assert server.ran == sessions
    await built.aclose()


async def test_an_answered_error_between_two_failures_keeps_the_session(monkeypatch):
    server = SessionServer()
    built, session = await _open(monkeypatch, server)
    await _call_answered(built, server, 503)
    server.on_call = lambda body: _reply(body, error={"code": -32602, "message": "bad argument"})
    with pytest.raises(HostError, match="bad argument"):
        await built.call_tool(session, name="t")
    await _call_answered(built, server, 503)
    await _call_answered(built, server, None)
    assert server.ran == ["s1"] * 4
    await built.aclose()


async def test_a_slow_call_that_fails_after_another_was_answered_keeps_the_session(monkeypatch):
    server = SessionServer()
    built, session = await _open(monkeypatch, server)
    await _call_answered(built, server, 503)
    slow = session.using()
    await slow.__aenter__()
    await _call_answered(built, server, None)
    refused = TransportError("answered 503", status=503)
    with pytest.raises(HostError, match="answered 503"):
        await slow.__aexit__(TransportError, refused, None)
    assert session.reusable, "the answer in between shows that the session is there"
    await _call_answered(built, server, 503)
    assert not session.reusable
    await built.aclose()


async def test_calls_that_fail_together_leave_the_session(monkeypatch):
    server = SessionServer()
    built, session = await _open(monkeypatch, server)
    server.on_call = lambda _body: httpx.Response(503)
    calls = [built.call_tool(session, name="t") for _ in range(4)]
    failed = await asyncio.gather(*calls, return_exceptions=True)
    assert all(isinstance(outcome, HostError) for outcome in failed)
    await _call_answered(built, server, None)
    assert server.ran == ["s1"] * 5
    await built.aclose()


async def test_a_call_after_a_restart_that_answered_503_runs_in_a_new_session(monkeypatch):
    server = SessionServer()
    built, _ = await _open(monkeypatch, server)
    await _call_answered(built, server, 503)
    server.live.clear()
    await _call_answered(built, server, None)
    assert (server.ran, server.refused) == (["s1", "s2"], 1)
    await built.aclose()


@pytest.mark.parametrize("broken", ["no answer", "cut short"])
async def test_a_broken_exchange_ends_the_session_and_is_not_sent_again(monkeypatch, broken):
    server = SessionServer()

    async def cut() -> Any:
        yield b'{"jsonrpc":'
        raise httpx.ReadError("connection reset")

    def answer(_body: dict[str, Any]) -> httpx.Response:
        if broken == "no answer":
            raise httpx.RemoteProtocolError("server disconnected")
        return httpx.Response(200, headers={"content-type": "application/json"}, content=cut())

    built, session = await _open(monkeypatch, server)
    server.on_call = answer
    with pytest.raises(HostError):
        await built.call_tool(session, name="t")
    assert server.ran == ["s1"]
    assert not session.reusable
    await _call_answered(built, server, None)
    assert server.ran == ["s1", "s2"]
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


async def test_a_server_of_an_earlier_revision_may_end_its_session(monkeypatch):
    server = SessionServer()
    server.revision = "2025-03-26"
    built, session = await _open(monkeypatch, server)
    server.live.clear()
    assert (await built.call_tool(session, name="t")).content
    assert server.ran == ["s2"]

    # The next session of a server that was replaced by one that nobody here speaks.
    server.live.clear()
    server.revision = "1999-01-01"
    with pytest.raises(HostError, match=r"refused a new one: .*1999-01-01.*2024-11-05") as raised:
        await built.call_tool(session, name="t")
    assert raised.value.kind == "protocol_incompatible"
    await built.aclose()


async def test_a_404_that_answers_the_call_on_a_stream_is_not_sent_again(monkeypatch):
    server = SessionServer()
    server.on_call = lambda body: _streamed(
        {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -1, "message": "no such record"}},
        status=404,
    )
    built, session = await _open(monkeypatch, server)

    with pytest.raises(HostError, match="answered 404 to 'tools/call'"):
        await built.call_tool(session, name="t")

    assert (server.ran, server.issued) == (["s1"], 1)
    await built.aclose()


async def test_a_late_reply_does_not_bring_an_ended_session_back(monkeypatch):
    upstream = SessionServer()
    started, release = asyncio.Event(), asyncio.Event()

    async def server(request: httpx.Request) -> httpx.Response:
        reply = await upstream(request)
        if b'"slow"' in request.content:
            started.set()
            await release.wait()
        return reply

    built, session = await _open(monkeypatch, server)
    slow = asyncio.create_task(built.call_tool(session, name="slow"))
    await started.wait()
    upstream.live.clear()
    await built.call_tool(session, name="t")
    release.set()
    await slow

    await built.call_tool(session, name="t")

    assert (upstream.ran, upstream.refused) == (["s1", "s2", "s2"], 1)
    await built.aclose()
    assert upstream.live == set()


async def test_a_call_refused_because_the_host_closed_the_session_is_not_sent_again(monkeypatch):
    upstream = SessionServer()
    started, deleted = asyncio.Event(), asyncio.Event()

    async def server(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            reply = await upstream(request)
            deleted.set()
            await asyncio.sleep(0.02)  # the refusal below arrives before this reply
            return reply
        if b"tools/call" in request.content and not deleted.is_set():
            started.set()
            await deleted.wait()
        return await upstream(request)

    built, session = await _open(monkeypatch, server)
    call = asyncio.create_task(built.call_tool(session, name="t"))
    await started.wait()
    await built.close(_KEY)

    with pytest.raises(HostError, match="the connection to this server was closed"):
        await call
    assert (upstream.ran, upstream.issued, upstream.live) == ([], 1, set())
    await built.aclose()


async def test_closing_while_a_new_session_is_agreed_ends_that_session(monkeypatch):
    upstream = SessionServer()
    opened, release = asyncio.Event(), asyncio.Event()

    async def server(request: httpx.Request) -> httpx.Response:
        reply = await upstream(request)
        if upstream.issued == 2 and not opened.is_set():
            opened.set()
            await release.wait()
        return reply

    built, session = await _open(monkeypatch, server)
    upstream.live.clear()
    call = asyncio.create_task(built.call_tool(session, name="t"))
    await opened.wait()
    closing = asyncio.create_task(built.close(_KEY))
    while session.reusable:
        await asyncio.sleep(0)
    await asyncio.sleep(0.01)
    release.set()
    await closing

    with pytest.raises(HostError, match="the connection to this server was closed"):
        await call
    assert (upstream.ran, upstream.live) == ([], set())
    await built.aclose()


@pytest.mark.parametrize("signed_in_again", [False, True])
async def test_a_refused_call_finishes_after_a_token_refresh_and_leaves_no_session(
    monkeypatch, signed_in_again
):
    """Neither a refreshed token nor another sign-in takes permission away from the calls in flight.

    The first keeps the session, and the second drains it.
    """
    upstream = SessionServer()
    started, release = asyncio.Event(), asyncio.Event()

    async def server(request: httpx.Request) -> httpx.Response:
        if b"tools/call" in request.content and not started.is_set():
            started.set()
            await release.wait()
        return await upstream(request)

    built, session = await _open(monkeypatch, server)
    call = asyncio.create_task(built.call_tool(session, name="t"))
    await started.wait()
    upstream.live.clear()
    now = replace(_CONNECTION, oauth_generation=int(signed_in_again), credential_version=2)
    await built.open(now, secret="refreshed", key=_KEY)
    release.set()

    assert (await call).content
    assert (upstream.ran, upstream.live) == (["s3" if signed_in_again else "s2"], {"s2"})
    await built.aclose()
    assert upstream.live == set()


@pytest.mark.parametrize("cancelled", [False, True])
async def test_a_new_session_that_is_not_confirmed_is_ended(monkeypatch, cancelled):
    upstream = SessionServer()
    confirming = asyncio.Event()

    async def server(request: httpx.Request) -> httpx.Response:
        if upstream.issued == 2 and b"notifications/initialized" in request.content:
            confirming.set()
            if cancelled:
                await asyncio.Event().wait()
            return httpx.Response(500)
        return await upstream(request)

    built, session = await _open(monkeypatch, server)
    upstream.live.clear()
    call = asyncio.create_task(built.call_tool(session, name="t"))
    await confirming.wait()
    if cancelled:
        call.cancel()
    with pytest.raises(asyncio.CancelledError if cancelled else HostError):
        await call

    assert (upstream.ran, upstream.issued, upstream.live) == ([], 2, set())
    await built.aclose()


async def test_a_large_streamed_result_is_measured_as_the_server_sent_it(monkeypatch):
    """Written again with ASCII escapes, this text is twice as long and over the limit."""
    server = SessionServer()
    text = "\u4f60" * 1_000_000
    server.on_call = lambda body: _streamed(
        {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"content": [{"type": "text", "text": text}]},
        }
    )
    built, session = await _open(monkeypatch, server)

    outcome = await built.call_tool(session, name="t")

    assert outcome.content[0].text.startswith("\u4f60" * 1000)
    await built.aclose()


@pytest.mark.parametrize("oversized", ["refusal", "new session", "reply to our answer"])
async def test_only_the_answer_to_a_call_tells_that_the_tool_ran(monkeypatch, oversized):
    """Another reply past the same limit says nothing about the call, or that it did not run."""
    upstream = SessionServer()

    async def server(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        if (oversized == "new session" and upstream.refused) or "result" in body:
            return _reply(body, result="x" * 1024)
        return await upstream(request)

    built, session = await _open(monkeypatch, server)
    monkeypatch.setattr(transports, "MAX_RESPONSE_BYTES", 1024)
    if oversized == "new session":
        upstream.live.clear()
    elif oversized == "refusal":
        upstream.on_call = lambda body: httpx.Response(500, content=b"x" * 1025)
    else:
        upstream.on_call = lambda body: _streamed(
            {"jsonrpc": "2.0", "id": "p1", "method": "ping"},
            {"jsonrpc": "2.0", "id": body["id"], "result": {"content": []}},
        )

    with pytest.raises(HostError, match="sent more data than the platform will read"):
        await built.call_tool(session, name="t")

    assert upstream.ran == ([] if oversized == "new session" else ["s1"])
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
        return _streamed(
            {"jsonrpc": "2.0", "id": "p1", "method": "ping"},
            {"jsonrpc": "2.0", "id": body["id"], "result": {"content": []}},
        )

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


_WITH_TOKEN = replace(_CONNECTION, auth=AuthProfile(kind=AuthKind.OAUTH, oauth=OAuthProfile()))


class TokenServer(SessionServer):
    """It takes the tokens in ``valid``, and may tie a session to the one that opened it."""

    def __init__(self, tied: int | None = None) -> None:
        super().__init__()
        self.valid = {"first"}
        #: The status that refuses another token in a session, or None for a server that takes it.
        self.tied = tied
        self.opened_by: dict[str, str] = {}
        #: The token of each request, with the method.
        self.seen: list[tuple[str, str]] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        token = request.headers["authorization"].removeprefix("Bearer ")
        sent = json.loads(request.content)["method"] if request.content else request.method
        self.seen.append((sent, token))
        session = request.headers.get("mcp-session-id", "")
        if token not in self.valid:
            return httpx.Response(401)
        if self.tied and session and self.opened_by.get(session) not in (None, token):
            return httpx.Response(self.tied, json={"error": "this Session has another token"})
        reply = await super().__call__(request)
        if sent == "initialize" and reply.is_success:
            self.opened_by[reply.headers["mcp-session-id"]] = token
        return reply


async def _open_with_token(monkeypatch: pytest.MonkeyPatch, server: Any) -> tuple[McpHost, Session]:
    return await _open(monkeypatch, server, _WITH_TOKEN, secret="first")


async def test_a_renewed_token_keeps_the_servers_session(monkeypatch):
    """A browser's page or a login may be kept in it, and tokens often live for an hour."""
    server = TokenServer()
    built, session = await _open_with_token(monkeypatch, server)
    await built.call_tool(session, name="t")
    for version, token in enumerate(("second", "third"), start=2):
        server.valid = {token}
        now = replace(_WITH_TOKEN, credential_version=version)
        assert await built.open(now, secret=token, key=_KEY) is session
        await built.call_tool(session, name="t")
    assert server.ran == ["s1"] * 3
    assert [token for sent, token in server.seen if sent == "tools/call"] == [
        "first",
        "second",
        "third",
    ]
    # A caller that read the connection before the renewal does not put the old token back.
    with pytest.raises(HostError, match="was changed"):
        await built.open(_WITH_TOKEN, secret="first", key=_KEY)
    await built.aclose()
    assert server.live == set()


@pytest.mark.parametrize(
    "change",
    [{"oauth_generation": 1}, {"authorization_epoch": 2}, {"config_revision": 2}],
    ids=lambda change: next(iter(change)),
)
async def test_another_sign_in_or_address_has_a_session_of_its_own(monkeypatch, change):
    server = TokenServer()
    server.valid.add("another")
    built, session = await _open_with_token(monkeypatch, server)
    now = replace(_WITH_TOKEN, credential_version=2, **change)
    second = await built.open(now, secret="another", key=_KEY)
    assert second is not session and session.ended
    assert server.live == {"s2"}
    assert [token for sent, token in server.seen if sent == "initialize"] == ["first", "another"]
    await built.aclose()


async def test_a_sign_in_that_was_only_begun_keeps_the_session(monkeypatch):
    built, session = await _open_with_token(monkeypatch, TokenServer())
    begun = replace(_WITH_TOKEN, oauth_generation=1)
    assert await built.open(begun, secret="first", key=_KEY) is session
    await built.aclose()


async def test_a_session_opened_during_a_sign_in_does_not_get_its_token(monkeypatch):
    """The sign-in may be to another account, and the session holds the state of the first."""
    server = TokenServer()
    server.valid.add("another")
    begun = replace(_WITH_TOKEN, oauth_generation=1)
    built, session = await _open(monkeypatch, server, begun, secret="first")
    completed = replace(begun, oauth_generation=2, credential_version=2)
    second = await built.open(completed, secret="another", key=_KEY)
    assert second is not session and server.live == {"s2"}
    await built.aclose()


async def test_the_right_is_asked_for_before_a_session_gets_a_renewed_token(monkeypatch):
    server = TokenServer()
    built, session = await _open_with_token(monkeypatch, server)
    withdrawn = AsyncMock(side_effect=HostError("the right ended"))
    with pytest.raises(HostError, match="the right ended"):
        await built.open(
            replace(_WITH_TOKEN, credential_version=2),
            secret="second",
            key=_KEY,
            still_in_force=withdrawn,
        )
    await built.call_tool(session, name="t")
    assert server.seen[-1] == ("tools/call", "first")
    await built.aclose()


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_a_session_tied_to_its_first_token_is_replaced(monkeypatch, status):
    """Its owner must not be told to sign in again for a token that is good."""
    server = TokenServer(tied=status)
    server.valid.add("second")
    built, session = await _open_with_token(monkeypatch, server)
    await built.call_tool(session, name="t")
    await built.open(replace(_WITH_TOKEN, credential_version=2), secret="second", key=_KEY)
    for _ in range(2):
        assert (await built.call_tool(session, name="t")).content
    assert server.ran == ["s1", "s2", "s2"]
    await built.aclose()


@pytest.mark.parametrize("status", [401, 403])
async def test_calls_that_meet_a_tied_session_together_all_run(monkeypatch, status):
    server = TokenServer(tied=status)
    server.valid.add("second")
    agreed = asyncio.Event()

    async def one_refusal_late(request: httpx.Request) -> httpx.Response:
        reply = await server(request)
        if request.content and json.loads(request.content).get("id") == late:
            await asyncio.wait_for(agreed.wait(), 10)
        if reply.is_success and "s2" in server.live and b"notifications/" in request.content:
            agreed.set()
        return reply

    late = ""
    built, session = await _open_with_token(monkeypatch, one_refusal_late)
    await built.call_tool(session, name="t")
    late = f"c{session.transport._next_id + 3}"
    await built.open(replace(_WITH_TOKEN, credential_version=2), secret="second", key=_KEY)
    results = await asyncio.gather(*(built.call_tool(session, name="t") for _ in range(3)))
    assert all(result.content for result in results)
    assert server.ran == ["s1", "s2", "s2", "s2"]
    await built.aclose()


@pytest.mark.parametrize(
    "refusal",
    [
        {"json": {"error": "you may not delete projects"}},
        {},
        {
            "text": "the scope session:write is missing",
            "headers": {"www-authenticate": 'Bearer error="insufficient_scope"'},
        },
    ],
    ids=["reason", "silent", "scope"],
)
async def test_a_missing_permission_keeps_the_session_after_a_renewal(monkeypatch, refusal):
    server = TokenServer()
    server.valid.add("second")
    built, session = await _open_with_token(monkeypatch, server)
    await built.open(replace(_WITH_TOKEN, credential_version=2), secret="second", key=_KEY)
    server.on_call = lambda _: httpx.Response(403, **refusal)
    with pytest.raises(HostError, match="rejected this connection's credential"):
        await built.call_tool(session, name="t")
    server.on_call = None
    assert (await built.call_tool(session, name="t")).content
    assert server.ran == ["s1", "s1"] and server.live == {"s1"}
    await built.aclose()


async def test_a_renewed_token_that_is_refused_everywhere_is_reported(monkeypatch):
    server = TokenServer()
    built, session = await _open_with_token(monkeypatch, server)
    await built.open(replace(_WITH_TOKEN, credential_version=2), secret="bad", key=_KEY)
    for _ in range(2):
        with pytest.raises(HostError, match="rejected this connection's credential") as caught:
            await built.call_tool(session, name="t")
        assert caught.value.kind == "needs_authorization"
    server.valid = {"third"}
    await built.open(replace(_WITH_TOKEN, credential_version=3), secret="third", key=_KEY)
    assert (await built.call_tool(session, name="t")).content
    assert server.ran == ["s1"]
    await built.aclose()


async def test_a_token_renewed_while_a_session_is_agreed_is_the_one_used(monkeypatch):
    server = TokenServer()
    server.valid.add("second")
    agreeing, release = asyncio.Event(), asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        if server.issued == 1 and b'"initialize"' in request.content:
            agreeing.set()
            await release.wait()
        return await server(request)

    built, session = await _open_with_token(monkeypatch, slow)
    server.live.clear()
    call = asyncio.create_task(built.call_tool(session, name="t"))
    await agreeing.wait()
    await built.open(replace(_WITH_TOKEN, credential_version=2), secret="second", key=_KEY)
    release.set()
    assert (await call).content
    assert server.seen[-1] == ("tools/call", "second")
    await built.aclose()

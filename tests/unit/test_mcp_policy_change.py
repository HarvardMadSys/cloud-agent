"""What the MCP listener does with a policy that an administrator changes while it runs."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.unit.test_mcp_upstream_sessions import _CONNECTION, SessionServer

from cloud_agent import settings
from cloud_agent.mcp import runtime, transports
from cloud_agent.mcp.host import HostError, Session, SessionKey
from cloud_agent.outbound import addresses

pytestmark = pytest.mark.asyncio

PRIVATE = "https://127.0.0.1:9/mcp"
PLAIN = "http://93.184.216.34/mcp"
PUBLIC = "https://93.184.216.34/mcp"

Save = Callable[[bool], None]


class RecordingServer(SessionServer):
    """A server that keeps the method and address of each request it got."""

    def __init__(self) -> None:
        super().__init__()
        self.got: list[tuple[str, str]] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.got.append((request.method, str(request.url)))
        return await super().__call__(request)


@pytest.fixture
def save():
    """Save both switches on or off, as the settings page does for every listener."""
    settings.reset_settings()
    revisions = iter(range(1, 100))

    def saved(allowed: bool) -> None:
        settings.apply_settings(
            next(revisions),
            {"mcp_allow_private_targets": allowed, "mcp_allow_plain_http": allowed},
        )

    saved(True)
    yield saved
    settings.reset_settings()


@pytest.fixture
async def listener(monkeypatch: pytest.MonkeyPatch, save: Save):
    monkeypatch.setattr(runtime, "_HOST_INSTANCE", None)
    yield runtime.get_host()
    await runtime.close_host()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> RecordingServer:
    answering = RecordingServer()
    monkeypatch.setattr(
        transports,
        "build_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(answering)),
    )
    return answering


async def _open(url: str, *, attempt: int = 1, connection_id: str = "1") -> Session:
    connection = replace(
        _CONNECTION,
        connection_id=connection_id,
        config=replace(_CONNECTION.config, url=url),
    )
    key = SessionKey(connection_id=connection_id, member=f"job:{attempt}")
    return await runtime.get_host().open(connection, secret=None, key=key)


async def _reap() -> None:
    """One maintenance pass in which every job and connection is live."""

    async def live(attempts: Any) -> dict[Any, set[int]]:
        return {attempt: {1, 2} for attempt in attempts}

    queries = SimpleNamespace(live_mcp_connections=live)
    await runtime.reap_host_sessions(SimpleNamespace(credential_queries=queries))


@pytest.mark.parametrize("url", [PRIVATE, PLAIN])
async def test_a_connection_opened_after_a_save_follows_it(listener, server, save, url):
    await _open(url, attempt=1)
    save(False)
    server.got.clear()

    with pytest.raises(HostError) as refused:
        await _open(url, attempt=2)

    assert refused.value.kind == "blocked_target"
    assert server.got == []
    save(True)
    assert await _open(url, attempt=3)


@pytest.mark.parametrize("url", [PRIVATE, PLAIN])
async def test_an_open_session_sends_no_request_a_save_refuses(listener, server, save, url):
    session = await _open(url)
    assert await listener.call_tool(session, name="t")
    save(False)
    server.got.clear()

    with pytest.raises(HostError) as refused:
        await listener.call_tool(session, name="t")

    assert refused.value.kind == "blocked_target"
    await _reap()
    assert session.ended and server.got == []


@pytest.mark.parametrize("url", [PRIVATE, PLAIN])
async def test_a_pass_after_a_save_closes_only_the_sessions_it_refuses(listener, server, save, url):
    refused = await _open(url, connection_id="1")
    allowed = await _open(PUBLIC, connection_id="2")
    await _reap()
    assert listener.session_keys() == [refused.key, allowed.key]
    save(False)
    server.got.clear()

    await _reap()

    assert refused.ended and listener.session_keys() == [allowed.key]
    # Not even the end of the session is sent to an address that may not be dialled.
    assert server.got == []
    assert await listener.call_tool(allowed, name="t")


async def test_a_pass_looks_names_up_only_after_a_save_and_keeps_one_it_cannot(
    listener, server, save, monkeypatch
):
    lookup = AsyncMock(return_value=[(2, 1, 6, "", ("93.184.216.34", 443))])
    monkeypatch.setattr("cloud_agent.outbound.addresses.look_up", lookup)
    session = await _open("https://mcp.example/mcp")
    lookup.reset_mock()
    await _reap()
    lookup.assert_not_awaited()

    save(False)
    lookup.side_effect = socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
    await _reap()

    lookup.assert_awaited_once()
    assert not session.ended
    lookup.side_effect, lookup.return_value = None, [(2, 1, 6, "", ("10.0.0.5", 443))]
    await _reap()
    assert session.ended


async def test_a_session_is_refused_for_an_address_its_name_has_left(
    listener, server, save, monkeypatch
):
    """The client may still hold a connection to it, which no lookup of the name shows."""
    lookup = AsyncMock(return_value=[(2, 1, 6, "", ("10.0.0.5", 443))])
    monkeypatch.setattr("cloud_agent.outbound.addresses.look_up", lookup)
    session = await _open("https://mcp.example/mcp")
    lookup.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
    assert await listener.call_tool(session, name="t")
    save(False)
    server.got.clear()

    with pytest.raises(HostError) as refused:
        await listener.call_tool(session, name="t")

    assert refused.value.kind == "blocked_target" and server.got == []
    assert await _open("https://mcp.example/mcp") is not session


async def test_an_address_dialled_for_a_replaced_session_is_checked_too(
    listener, server, save, monkeypatch
):
    """The two sessions share the client, and so the connections it holds."""
    public, private = ([(2, 1, 6, "", (ip, 443))] for ip in ("93.184.216.34", "10.0.0.5"))
    lookup = AsyncMock(return_value=public)
    monkeypatch.setattr("cloud_agent.outbound.addresses.look_up", lookup)
    session = await _open("https://mcp.example/mcp")
    server.live.clear()
    lookup.reset_mock()
    # The refused call, the two requests that open the new session, and the call in it.
    lookup.side_effect = [public, private, private, public]
    assert await listener.call_tool(session, name="t")
    assert (lookup.await_count, server.ran) == (4, ["s2"])
    lookup.side_effect = None
    save(False)
    server.got.clear()

    with pytest.raises(HostError) as refused:
        await listener.call_tool(session, name="t")

    assert refused.value.kind == "blocked_target" and server.got == []


@pytest.mark.parametrize("url", [PRIVATE, PLAIN])
async def test_a_save_during_the_name_lookup_refuses_that_request(
    listener, server, save, monkeypatch, url
):
    session = await _open(url)
    server.got.clear()
    look_up = addresses.look_up

    async def saved_meanwhile(host: str, port: int) -> Any:
        found = await look_up(host, port)
        save(False)
        return found

    monkeypatch.setattr(addresses, "look_up", saved_meanwhile)
    with pytest.raises(HostError) as refused:
        await listener.call_tool(session, name="t")

    assert refused.value.kind == "blocked_target" and server.got == []


async def test_the_rest_of_an_answer_is_not_asked_of_a_server_a_save_refuses(
    listener, server, save, monkeypatch
):
    monkeypatch.setattr(transports, "_RESUME_DELAY_S", 0)
    session = await _open(PRIVATE)

    def interrupted(_body: dict[str, Any]) -> httpx.Response:
        save(False)
        return httpx.Response(
            200, content=b"id: e1\ndata:\n\n", headers={"content-type": "text/event-stream"}
        )

    server.on_call = interrupted
    with pytest.raises(HostError, match="may have run") as refused:
        await listener.call_tool(session, name="t")

    assert refused.value.kind == "blocked_target"
    assert "GET" not in [method for method, _ in server.got]


@pytest.mark.parametrize("answering", [False, True])
async def test_a_call_that_runs_when_a_save_refuses_its_server_ends_with_the_session(
    listener, save, answering
):
    """Over a real connection, which the call would otherwise hold for as long as the tool runs."""
    calling, hung_up = asyncio.Event(), asyncio.Event()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while head := await reader.readuntil(b"\r\n\r\n"):
                fields = dict(
                    line.lower().split(": ", 1) for line in head.decode().split("\r\n")[1:-2]
                )
                body = json.loads(await reader.readexactly(int(fields["content-length"])))
                if body["method"] == "tools/call":
                    if answering:
                        writer.write(
                            b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
                            b"transfer-encoding: chunked\r\n\r\n"
                        )
                        await writer.drain()
                    calling.set()
                    await reader.read()
                    return
                answer = httpx.Response(202)
                if "id" in body:
                    result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {}}
                    refusal = {"code": -32601, "message": "Method not found"}
                    member = (
                        {"result": result} if body["method"] == "initialize" else {"error": refusal}
                    )
                    answer = httpx.Response(
                        200, json={"jsonrpc": "2.0", "id": body["id"], **member}
                    )
                writer.write(
                    f"HTTP/1.1 {answer.status_code} OK\r\ncontent-type: application/json\r\n"
                    f"content-length: {len(answer.content)}\r\n\r\n".encode()
                    + answer.content
                )
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            if calling.is_set():
                hung_up.set()
            writer.close()

    upstream = await asyncio.start_server(serve, "127.0.0.1", 0)
    try:
        session = await _open(f"http://127.0.0.1:{upstream.sockets[0].getsockname()[1]}/mcp")
        call = asyncio.create_task(listener.call_tool(session, name="slow"))
        await asyncio.wait_for(calling.wait(), timeout=5)
        await _reap()
        assert not call.done()
        save(False)

        await _reap()

        with pytest.raises(HostError) as ended:
            await asyncio.wait_for(call, timeout=5)
        assert str(ended.value) == (
            "an administrator no longer allows connections to this server's address. "
            "The tool may have run: check before calling it again."
        )
        assert ended.value.kind == "blocked_target"
        await asyncio.wait_for(hung_up.wait(), timeout=5)
        assert listener.session_keys() == []
    finally:
        upstream.close()

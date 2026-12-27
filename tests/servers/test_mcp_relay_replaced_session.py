"""A tool call whose upstream session ends before the call is sent, because another call failed."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi import HTTPException
from tests.servers.test_mcp_relay_host import (
    _HOST_URL,
    _auth,
    _rpc,
    _secrets as _secrets,
    client as client,
    store as store,
)
from tests.unit.test_mcp_upstream_sessions import SessionServer

from cloud_agent.api import mcp_relay
from cloud_agent.mcp import host as host_module, runtime as mcp_runtime
from cloud_agent.mcp.host import HostError, McpHost
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.transports import connect_streamable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

pytestmark = pytest.mark.asyncio


@pytest.fixture()
async def upstream(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[SessionServer, McpHost]]:
    server = SessionServer()

    async def connect(config: Any) -> Any:
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        return await connect_streamable(config, client=client)

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    built = McpHost(policy=EgressPolicy(allow_private=True, allow_plain_http=True))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    yield server, built
    await built.aclose()


async def _another_call_fails(server: SessionServer, built: McpHost) -> None:
    def broken(_body: dict[str, Any]) -> httpx.Response:
        raise httpx.RemoteProtocolError("server disconnected")

    server.on_call = broken
    [session] = built._sessions.values()
    with pytest.raises(HostError):
        await built.call_tool(session, name="other")
    server.on_call = None


@pytest.mark.parametrize("still_allowed", [True, False])
async def test_a_call_whose_session_ended_before_it_was_sent_gets_a_new_one(
    client, upstream, monkeypatch, still_allowed
) -> None:
    server, built = upstream
    recheck: Callable[..., Any] = mcp_relay.recheck_authorized
    checks = 0

    async def recheck_while_another_fails(authorized: Any, storage: Any) -> None:
        nonlocal checks
        checks += 1
        if checks == 1:
            await _another_call_fails(server, built)
        elif not still_allowed:
            raise HTTPException(409, "This turn has ended.")
        await recheck(authorized, storage)

    monkeypatch.setattr(mcp_relay, "recheck_authorized", recheck_while_another_fails)
    call = _rpc("tools/call", name="docs__search", arguments={"q": "x"})
    reply = (await client.post(_HOST_URL, json=call, headers=_auth())).json()

    assert checks == 2, "the caller's right is read again after the new session was opened"
    if still_allowed:
        assert reply["result"]["content"][0]["text"] == "ok"
        assert server.ran == ["s1", "s2"]
    else:
        assert reply["error"]["message"] == "This turn has ended."
        assert server.ran == ["s1"]

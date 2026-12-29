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

from cloud_agent.mcp import host as host_module, runtime as mcp_runtime
from cloud_agent.mcp.host import HostError, McpHost
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.mcp.transports import connect_streamable
from cloud_agent.outbound.addresses import EgressPolicy
from cloud_agent.relays.mcp import relay as mcp_relay

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

pytestmark = pytest.mark.asyncio


class _Recorder(SessionServer):
    """The server, recording the address and the credential of each request and each call."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: set[tuple[str, str]] = set()
        self.callers: list[tuple[str, str]] = []
        self.silent_at: str | None = None

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.add((str(request.url), request.headers["authorization"]))
        if str(request.url) == self.silent_at:
            raise httpx.ConnectError("refused")
        if b"tools/call" in request.content:
            self.callers.append((str(request.url), request.headers["authorization"]))
        return await super().__call__(request)


@pytest.fixture()
async def upstream(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[_Recorder, McpHost]]:
    server = _Recorder()

    async def connect(config: Any) -> Any:
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        return await connect_streamable(config, client=client)

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    built = McpHost(policy=lambda: EgressPolicy(allow_private=True, allow_plain_http=True))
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
        if checks == 2:
            await _another_call_fails(server, built)
        elif checks > 2 and not still_allowed:
            raise HTTPException(409, "This turn has ended.")
        await recheck(authorized, storage)

    monkeypatch.setattr(mcp_relay, "recheck_authorized", recheck_while_another_fails)
    call = _rpc("tools/call", name="docs__search", arguments={"q": "x"})
    reply = (await client.post(_HOST_URL, json=call, headers=_auth())).json()

    if still_allowed:
        assert checks == 4, "the caller's right is read before and after a session is opened"
        assert reply["result"]["content"][0]["text"] == "ok"
        assert server.ran == ["s1", "s2"]
    else:
        assert reply["error"]["message"] == "This turn has ended."
        assert server.ran == ["s1"]


_CHANGES: dict[str, dict[str, Any]] = {
    "token": {"access_token_ciphertext": "renewed-secret", "credential_version": 2},
    "address": {"url": "http://127.0.0.1:10/mcp", "config_revision": 2, "authorization_epoch": 2},
    "authorization": {"authorization_epoch": 2, "credential_version": 2},
    "disabled": {"enabled": False},
    "stopped": {"status": "disabled"},
    "deleted": {"deleted_at": "2026-01-01T00:00:00Z"},
}
_OLD = ("http://127.0.0.1:9/mcp", "Bearer Docs-secret")
_RENEWED = ("http://127.0.0.1:9/mcp", "Bearer renewed-secret")


def _change(row: dict[str, Any], change: str) -> None:
    values = dict(_CHANGES[change])
    if "access_token_ciphertext" in values:
        values["access_token_ciphertext"] = mcp_cipher().encrypt("renewed-secret")
    row.update(values)


@pytest.mark.parametrize("before", ["session", "recheck"])
@pytest.mark.parametrize("change", ["token", "address", "authorization"])
async def test_a_call_read_before_a_change_never_goes_to_the_old_server(
    client, store, upstream, monkeypatch, change, before
) -> None:
    """A call after the change opens a session while this one waits, which must survive."""
    server, built = upstream
    row = store.connections[8]
    call = _rpc("tools/call", name="docs__search", arguments={"q": "x"})
    waited = {
        "session": (mcp_relay, "_host_session"),
        "recheck": (mcp_relay, "recheck_authorized"),
    }[before]
    original = getattr(*waited)
    changed = False

    async def after_a_change(*args: Any) -> Any:
        nonlocal changed
        # The first recheck is made while the session is opened, when no other call can open one.
        if not changed and (before == "session" or built._sessions):
            changed = True
            _change(row, change)
            newer = (await client.post(_HOST_URL, json=call, headers=_auth())).json()
            assert newer["result"]["content"][0]["text"] == "ok"
        return await original(*args)

    monkeypatch.setattr(*waited, after_a_change)
    reply = (await client.post(_HOST_URL, json=call, headers=_auth())).json()

    [kept] = built._sessions.values()
    new_session = kept.transport.session_id
    assert kept.reusable and new_session in server.live
    if change == "token":
        assert reply["result"]["content"][0]["text"] == "ok"
        assert server.ran == [new_session] * 2
        assert server.callers[-1] == _RENEWED
    else:
        assert "connection or its settings changed" in reply["error"]["message"]
        assert server.ran == [new_session]


@pytest.mark.parametrize("before", ["session", "recheck"])
@pytest.mark.parametrize("change", list(_CHANGES))
async def test_a_change_that_no_other_call_has_seen_stops_a_waiting_call(
    client, store, upstream, monkeypatch, change, before
) -> None:
    server, built = upstream
    call = _rpc("tools/call", name="docs__search", arguments={"q": "x"})
    name = {"session": "_host_session", "recheck": "recheck_authorized"}[before]
    original = getattr(mcp_relay, name)
    changed = False

    async def after_a_change(*args: Any) -> Any:
        nonlocal changed
        if not changed and (before == "session" or built._sessions):
            changed = True
            _change(store.connections[8], change)
        return await original(*args)

    monkeypatch.setattr(mcp_relay, name, after_a_change)
    reply = (await client.post(_HOST_URL, json=call, headers=_auth())).json()

    assert changed
    assert server.callers == ([_RENEWED] if change == "token" else [])
    assert ("error" in reply) == (change != "token")
    if before == "session":
        assert _OLD not in server.requests, "the server is not asked for a session either"


async def test_a_waiting_call_does_not_use_the_old_address_when_the_new_one_is_down(
    client, store, upstream, monkeypatch
) -> None:
    server, _built = upstream
    call = _rpc("tools/call", name="docs__search", arguments={"q": "x"})
    server.silent_at = _CHANGES["address"]["url"]
    original = mcp_relay._host_session
    changed = False

    async def after_a_change(*args: Any) -> Any:
        nonlocal changed
        if not changed:
            changed = True
            _change(store.connections[8], "address")
            newer = (await client.post(_HOST_URL, json=call, headers=_auth())).json()
            assert "could not be reached" in newer["error"]["message"]
        return await original(*args)

    monkeypatch.setattr(mcp_relay, "_host_session", after_a_change)
    reply = (await client.post(_HOST_URL, json=call, headers=_auth())).json()

    assert "connection or its settings changed" in reply["error"]["message"]
    assert {url for url, _ in server.requests} == {server.silent_at}

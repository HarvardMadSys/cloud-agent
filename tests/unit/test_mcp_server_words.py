"""What the platform repeats of a server that refuses a request or redirects it."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest
from tests.unit.test_mcp_upstream_sessions import _CONNECTION, _KEY, SessionServer, _reply

from cloud_agent.mcp import host as host_module
from cloud_agent.mcp.host import HostError, McpHost, Session
from cloud_agent.mcp.models import AuthKind, AuthProfile, HeaderAuth
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.transports import connect_streamable

pytestmark = pytest.mark.asyncio

_SECRET = "Correct-Horse-7"


async def _open(
    monkeypatch: pytest.MonkeyPatch, server: Any, *, path: str = "/mcp", scheme: str = "Bearer"
) -> tuple[McpHost, Session]:
    async def connect(config: Any) -> Any:
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        return await connect_streamable(config, client=client)

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    connection = replace(
        _CONNECTION,
        config=replace(_CONNECTION.config, url=f"https://127.0.0.1:9{path}"),
        auth=AuthProfile(kind=AuthKind.STATIC, header=HeaderAuth("Authorization", scheme)),
    )
    built = McpHost(policy=EgressPolicy(allow_private=True))
    return built, await built.open(connection, secret=_SECRET, key=_KEY)


async def _refused(monkeypatch: pytest.MonkeyPatch, reply: Any, **options: Any) -> str:
    """What the agent reads when a tool call is answered with ``reply``."""
    server = SessionServer()
    built, session = await _open(monkeypatch, server, **options)
    server.on_call = reply
    with pytest.raises(HostError) as caught:
        await built.call_tool(session, name="t")
    await built.aclose()
    return str(caught.value)


@pytest.mark.parametrize("status", [400, 402, 404, 422, 500])
async def test_a_refusal_carries_the_servers_reason(monkeypatch, status):
    """An agent can correct a bad argument, and an owner can renew a licence, only if told."""
    error = {"code": -32602, "message": "project_id is missing"}
    said = await _refused(monkeypatch, lambda body: _reply(body, status=status, error=error))
    assert said == (
        f"the server answered {status} to 'tools/call' and said: \"project_id is missing\""
    )


async def test_a_refusal_without_the_requests_id_carries_the_reason_too(monkeypatch):
    error = {"code": -32600, "message": "Bad Request: no such mode"}
    body = {"jsonrpc": "2.0", "id": "server-error", "error": error}
    said = await _refused(monkeypatch, lambda _: httpx.Response(400, json=body))
    assert said.endswith('said: "Bad Request: no such mode"')


async def test_a_servers_reason_is_one_short_quoted_line(monkeypatch):
    message = 'no\x1b[31m "quota"\r\nleft\u202e\x00 \ud800' + " and so on" * 100_000
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": 1, "message": message}})
    said = await _refused(monkeypatch, lambda _: httpx.Response(429, content=body))
    assert said.startswith(
        "the server answered 429 to 'tools/call' and said: \"no [31m 'quota' left and so on"
    )
    assert said.isprintable() and said.endswith('…"') and len(said) < 400


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"<html>Bad Request</html>",
        b"[]",
        b"\xff",
        b'{"jsonrpc":"2.0","id":true,"error":{"message":7}}',
        b'{"jsonrpc":"2.0","id":1,"error":"text"}',
        b'{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":" "}}',
        b"[" * 100_000,
    ],
)
async def test_a_body_that_gives_no_reason_leaves_the_status(monkeypatch, content):
    said = await _refused(monkeypatch, lambda _: httpx.Response(400, content=content))
    assert said == "the server answered 400 to 'tools/call'"


@pytest.mark.parametrize(
    "repeated",
    [
        _SECRET,
        f"Bearer {_SECRET}",
        _SECRET.lower(),
        " ".join(_SECRET),
        "Correct-\u200bHorse-7",
        "Correct%2DHorse%2D7",
        "abcdefghij0123456789xyz",
        "the-query-key",
        "another-key",
    ],
)
async def test_a_reason_that_repeats_a_credential_is_left_out(monkeypatch, repeated):
    error = {"code": 1, "message": f"the key {repeated} may not do this"}
    said = await _refused(
        monkeypatch,
        lambda body: _reply(body, status=400, error=error),
        path="/abcdefghij0123456789xyz/mcp?key=the-query-key&key=another-key",
    )
    assert said == "the server answered 400 to 'tools/call'"


async def test_a_setting_in_the_address_hides_no_reason(monkeypatch):
    error = {"code": 1, "message": "1 json document over http is too large"}
    said = await _refused(
        monkeypatch,
        lambda body: _reply(body, status=400, error=error),
        path="/mcp?v=1&format=json&transport=http",
    )
    assert "1 json document over http is too large" in said


@pytest.mark.parametrize(
    ("location", "named"),
    [
        ("/mcp/", "the same address with a slash at its end"),
        ("https://127.0.0.1:9/mcp/?again=1", "the same address with a slash at its end"),
        ("https://mcp.example.com/v2/mcp", "https://mcp.example.com/v2/mcp"),
        ("https://user:pw@mcp.example.com/mcp?token=x#y", "https://mcp.example.com/mcp"),
        ("https://mcp.example.com/k/abcdefghij0123456789xyz", "https://mcp.example.com"),
        (f"https://mcp.example.com/{_SECRET}/mcp", "another address"),
        ("ftp://mcp.example.com/mcp", "another address"),
        ("https://[bad", "another address"),
        ("", "another address"),
        ("/mcp", "another address"),
    ],
)
async def test_an_address_that_redirects_is_named_and_not_followed(monkeypatch, location, named):
    """Starlette and FastAPI answer ``/mcp`` so when the server is mounted at ``/mcp/``."""
    asked = []

    async def moved(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(307, headers={"location": location})

    with pytest.raises(HostError) as caught:
        await _open(monkeypatch, moved)
    said, _, advice = str(caught.value).partition("; ")
    assert said == f"the server redirects to {named}, and a connection follows no redirect"
    # Only the owner may decide to give the credential to a host that the server names.
    same_host = "127.0.0.1" in location or location in ("/mcp/", "/mcp", "")
    assert ("save it in this connection" in advice) is same_host
    assert ("that is another host" in advice) is not same_host
    assert set(asked) == {"https://127.0.0.1:9/mcp"}


async def test_an_address_with_a_slash_too_many_is_named(monkeypatch):
    async def moved(_: httpx.Request) -> httpx.Response:
        return httpx.Response(308, headers={"location": "/mcp"})

    with pytest.raises(HostError, match="without the slash at its end"):
        await _open(monkeypatch, moved, path="/mcp/")


async def test_a_redirected_call_did_not_run(monkeypatch):
    """So the agent is not told that the tool may have run."""
    said = await _refused(
        monkeypatch, lambda _: httpx.Response(302, headers={"location": "/sign-in"})
    )
    assert "redirects to https://127.0.0.1:9/sign-in" in said and "may have run" not in said

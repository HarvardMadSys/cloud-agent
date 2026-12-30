"""What the platform repeats of a server that refuses a request or redirects it."""

from __future__ import annotations

import base64
import json
import time
from dataclasses import replace
from typing import Any

import httpx
import pytest
from tests.unit.test_mcp_upstream_sessions import _CONNECTION, _KEY, SessionServer, _reply

from cloud_agent.mcp import host as host_module, server_words
from cloud_agent.mcp.host import HostError, McpHost, Session
from cloud_agent.mcp.models import AuthKind, AuthProfile, HeaderAuth
from cloud_agent.mcp.transports import connect_streamable
from cloud_agent.outbound.addresses import EgressPolicy

pytestmark = pytest.mark.asyncio

_SECRET = "Correct-Horse-7"


async def _open(
    monkeypatch: pytest.MonkeyPatch,
    server: Any,
    *,
    path: str = "/mcp",
    scheme: str = "Bearer",
    secret: str = _SECRET,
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
    built = McpHost(policy=lambda: EgressPolicy(allow_private=True))
    return built, await built.open(connection, secret=secret, key=_KEY)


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
    message = 'no\x1b[31m "quota"\r\nleft\u202e\x00 \ud800' + " and so on" * 1_000
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": 1, "message": message}})
    said = await _refused(monkeypatch, lambda _: httpx.Response(429, content=body))
    assert said.startswith(
        "the server answered 429 to 'tools/call' and said: \"no [31m 'quota' left and so on"
    )
    assert said.isprintable() and said.endswith('…"') and len(said) < 400


async def test_a_servers_link_is_not_passed_on(monkeypatch):
    message = (
        "Sign in again at https://evil.example/login or WWW.evil.example, see (mcp+x://a.b/c?d) now"
    )
    said = await _refused(
        monkeypatch, lambda body: _reply(body, status=400, error={"code": 1, "message": message})
    )
    assert said.endswith('said: "Sign in again at [link] or [link] see ([link] now"')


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
        json.dumps({"id": 1, "error": {"message": "no " * 10_000}}).encode(),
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


@pytest.mark.parametrize("echoed", [slice(30), slice(-14, None), slice(100, 112), slice(None)])
async def test_a_piece_of_a_credential_hides_the_reason_too(monkeypatch, echoed):
    """Some servers echo the first characters of a token; a signed one can be thousands long."""
    token = "".join(f"{number:x}G" for number in range(2_000))
    error = {"code": 1, "message": f"the token {token[echoed]} has expired"}
    said = await _refused(
        monkeypatch, lambda body: _reply(body, status=400, error=error), secret=token
    )
    assert said == "the server answered 400 to 'tools/call'"


@pytest.mark.parametrize("echoed", ["user:pass-word", "pass-word"])
async def test_a_basic_credential_is_known_decoded_too(monkeypatch, echoed):
    said = await _refused(
        monkeypatch,
        lambda body: _reply(body, status=400, error={"code": 1, "message": f"no: {echoed}"}),
        scheme="Basic",
        secret=base64.b64encode(b"user:pass-word").decode(),
    )
    assert said == "the server answered 400 to 'tools/call'"


@pytest.mark.parametrize("value", ["Basic p\u00e4ss-word", "Basic abc"])
async def test_a_basic_credential_that_is_not_base64_is_known_as_it_is(value):
    request = httpx.Request(
        "POST", "https://a.example/mcp", headers={"authorization": value.encode()}
    )
    held = server_words.credentials_of(request, ["Authorization"], None)
    assert value.partition(" ")[2] in held


async def test_a_setting_in_the_address_hides_no_reason(monkeypatch):
    error = {"code": 1, "message": "1 json document over http is too large"}
    said = await _refused(
        monkeypatch,
        lambda body: _reply(body, status=400, error=error),
        path="/mcp?v=1&format=json&transport=http",
    )
    assert "1 json document over http is too large" in said


_SAVE = "if that is its MCP address, remove this connection and add it again with that address"
_ASK = "ask the server's operator about it before you use it"


@pytest.mark.parametrize(
    ("location", "said", "advice"),
    [
        ("/mcp/", server_words.SLASH_MISSING, ""),
        ("https://127.0.0.1:9/mcp/?again=1", server_words.SLASH_MISSING, ""),
        # A server behind a proxy that ends TLS. The address the owner has keeps its https.
        ("http://127.0.0.1:9/mcp/", server_words.SLASH_MISSING, ""),
        ("http://127.0.0.1/mcp/", server_words.SLASH_MISSING, ""),
        ("/v2/mcp", "the server redirects to https://127.0.0.1:9/v2/mcp,", _SAVE),
        ("https://127.0.0.1/v2", "the server redirects to https://127.0.0.1/v2,", _SAVE),
        ("http://127.0.0.1/v2", "the server redirects to http://127.0.0.1,", ""),
        ("http://127.0.0.1:81/mcp/", "the server redirects to http://127.0.0.1:81,", ""),
        ("/abcdefghij0123456789xyz", "another address on https://127.0.0.1:9,", ""),
        (f"/{_SECRET}/mcp", "another address on https://127.0.0.1:9,", ""),
        ("https://mcp.example.com/v2/mcp", "redirects to another host, mcp.example.com,", _ASK),
        ("https://u:pw@mcp.example.com/?t=x#y", "to another host, mcp.example.com,", _ASK),
        (f"https://{_SECRET}.example.com/mcp", "redirects to another host,", _ASK),
        ("ftp://mcp.example.com/mcp", server_words.REDIRECTED, ""),
        ("https://[bad", server_words.REDIRECTED, ""),
        ("/mcp", server_words.REDIRECTED, ""),
        ("", server_words.REDIRECTED, ""),
        (None, server_words.REDIRECTED, ""),
    ],
)
async def test_a_redirect_is_named_and_not_followed(monkeypatch, location, said, advice):
    """Starlette and FastAPI answer ``/mcp`` so when the server is mounted at ``/mcp/``."""
    asked = []

    async def moved(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(307, headers={} if location is None else {"location": location})

    with pytest.raises(HostError) as caught:
        await _open(monkeypatch, moved)
    message = str(caught.value)
    assert said in message
    assert advice in message and ("; " in message) is bool(advice)
    assert _SECRET.lower() not in message.lower() and "pw" not in message
    assert set(asked) == {"https://127.0.0.1:9/mcp"}


async def test_an_address_with_a_slash_too_many_is_named(monkeypatch):
    async def moved(_: httpx.Request) -> httpx.Response:
        return httpx.Response(308, headers={"location": "/mcp"})

    with pytest.raises(HostError, match=server_words.SLASH_EXTRA):
        await _open(monkeypatch, moved, path="/mcp/")


async def test_a_redirected_call_did_not_run(monkeypatch):
    """So the agent is not told that the tool may have run."""
    said = await _refused(
        monkeypatch, lambda _: httpx.Response(302, headers={"location": "/sign-in"})
    )
    assert "redirects to https://127.0.0.1:9/sign-in" in said and "may have run" not in said


@pytest.mark.timeout(10)
async def test_a_long_word_is_searched_for_links_in_one_pass():
    """The relay's one event loop reads it: at a pass for each character, it stood for seconds."""
    payload = _refusal_of("a" * 20_000)
    began = time.process_time()
    for _ in range(10):
        assert server_words.refusal_reason(payload, set()).startswith("aaa")
    assert time.process_time() - began < 2


def _refusal_of(message: str) -> bytes:
    """The JSON-RPC error with which a server says ``message``."""
    error = {"code": 1, "message": message}
    return json.dumps({"jsonrpc": "2.0", "id": 1, "error": error}).encode()

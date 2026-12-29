"""Testing a connection answers whatever text its server sends, and stores what it can.

Postgres refuses NUL, half a surrogate pair and ``NaN``. The test route reads the
server through the real protocol host, and the store is the real one.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api import mcp_connections as api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.mcp import host as host_module
from cloud_agent.mcp.transports import connect_streamable
from cloud_agent.outbound.addresses import EgressPolicy

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-owner"
_PATH = "/v1/agent/mcp/connections"

#: Written as a server writes it, so ``NaN`` and the escapes reach the parser.
_TOOLS = r"""[
    {"name": "split", "description": "Splits on \u0000 bytes"},
    {"name": "cut", "description": "cut emoji \ud83d", "annotations": {"title": "\ud83d"}},
    {"name": "mean", "inputSchema": {"properties": {"t\u0000": {"default": NaN}}}},
    {"name": "bad \u0000 name"}
]"""


def _server(answer: str) -> Any:
    """A stateless MCP server whose ``tools/list`` answers with the ``answer`` member as written."""

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        reply = answer
        if body["method"] == "server/discover":
            reply = (
                r'"result": {"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}},'
                r' "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "d\u0000c"}}}'
            )
        text = f'{{"jsonrpc": "2.0", "id": "{body["id"]}", {reply}}}'
        return httpx.Response(200, text=text, headers={"content-type": "application/json"})

    return handle


async def _test(monkeypatch: pytest.MonkeyPatch, store: Any, answer: str) -> tuple[Any, Any, Any]:
    """Press Test on a new connection: the answer, the connection as listed, and its snapshot."""

    async def connect(config: Any) -> Any:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_server(answer)))
        return await connect_streamable(config, client=client)

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    monkeypatch.setattr(api, "_policy", lambda: EgressPolicy(allow_private=True))
    row = await store.mcp.create_mcp_connection(
        user_id=_OWNER,
        label="Docs",
        transport="streamable-http",
        location="remote",
        url="https://127.0.0.1:9/mcp",
        launch_spec=None,
        auth_kind="none",
        auth_config={},
    )
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": _OWNER}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        tested = await client.post(f"{_PATH}/{row['id']}/test")
        listed = await client.get(_PATH)
    assert tested.status_code == 200, tested.text
    [connection] = listed.json()["connections"]
    return tested.json(), connection, await store.mcp.get_mcp_capabilities(connection_id=row["id"])


async def test_a_catalogue_postgres_cannot_store_as_sent_is_repaired(monkeypatch, storage):
    tested, connection, stored = await _test(
        monkeypatch, storage, f'"result": {{"tools": {_TOOLS}}}'
    )

    assert (tested["ok"], tested["tool_count"]) == (True, 3)
    assert (connection["status"], connection["server_name"]) == ("active", "d\ufffdc")
    # A name is never repaired: the server knows no tool by the repaired one.
    split, cut, mean = stored["tools"]
    assert [tool["name"] for tool in stored["tools"]] == ["split", "cut", "mean"]
    assert split["description"] == "Splits on \ufffd bytes"
    assert (cut["description"], cut["annotations"]) == ("cut emoji \ufffd", {"title": "\ufffd"})
    assert mean["input_schema"] == {"properties": {"t\ufffd": {"default": None}}}


async def test_an_error_postgres_cannot_store_as_sent_is_repaired(monkeypatch, storage):
    tested, connection, _ = await _test(
        monkeypatch, storage, r'"error": {"code": -32000, "message": "bad \u0000 byte \ud83d"}'
    )
    assert (tested["ok"], tested["message"]) == (False, "bad \ufffd byte \ufffd")
    assert (connection["status"], connection["error_detail"]) == (
        "error",
        "bad \ufffd byte \ufffd",
    )

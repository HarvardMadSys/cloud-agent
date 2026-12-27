"""A tool call that ran is reported as having run, whatever its result holds.

The real protocol host stands before a stateless server that answers as told. An
agent that is told a write failed repeats it, and the write happens twice.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.servers.test_mcp_relay_host import (
    _HOST_URL,
    _auth,
    _rpc,
    _secrets as _secrets,
    client as client,
    store as store,
)

from cloud_agent.api import mcp_relay
from cloud_agent.mcp import host as host_module, runtime as mcp_runtime
from cloud_agent.mcp.host import HostLimits, McpHost
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.sse import MAX_EVENT_BYTES
from cloud_agent.mcp.transports import MAX_RESPONSE_BYTES, connect_streamable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio


class Upstream:
    """A stateless MCP server that writes each result exactly as a test gives it."""

    def __init__(self) -> None:
        self.ran = 0
        self.result = "{}"
        self.streams = False

    def answer(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "server/discover":
            result = '{"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}}'
        else:
            self.ran += 1
            result = self.result
        text = f'{{"jsonrpc":"2.0","id":"{body["id"]}","result":{result}}}'
        if self.streams:
            sse = {"content-type": "text/event-stream"}
            return httpx.Response(200, text=f"data: {text}\n\n", headers=sse)
        return httpx.Response(200, text=text, headers={"content-type": "application/json"})


@pytest.fixture()
async def upstream(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Upstream]:
    server = Upstream()

    async def connect(config: Any) -> Any:
        return await connect_streamable(
            config, client=httpx.AsyncClient(transport=httpx.MockTransport(server.answer))
        )

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    built = McpHost(
        policy=EgressPolicy(allow_private=True, allow_plain_http=True),
        limits=HostLimits(max_content_bytes=1024, max_binary_bytes=2 * 1024 * 1024),
    )
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    yield server
    await built.aclose()


async def _call(client: httpx.AsyncClient) -> dict[str, Any]:
    """Call the tool as a CLI does, over the stream the relay keeps alive."""
    response = await client.post(
        _HOST_URL,
        json=_rpc("tools/call", name="docs__search", arguments={}),
        headers={**_auth(), "accept": "application/json, text/event-stream"},
    )
    (data,) = [line for line in response.text.splitlines() if line.startswith("data:")]
    return json.loads(data.removeprefix("data:"))


@pytest.mark.parametrize(
    ("result", "told"),
    [
        # What a JavaScript server sends after `text.slice(0, n)` cut an emoji in half.
        pytest.param(
            r'{"content": [{"type": "text", "text": "Created issue 7: \ud83d"}]}',
            {"content": [{"type": "text", "text": "Created issue 7: \ufffd"}]},
            id="half-an-emoji",
        ),
        pytest.param(
            r'{"content": [{"type": "resource_link", "uri": "docs://7", "name": "\ud83d"}],'
            r' "structuredContent": {"\ud83d": 1}}',
            {
                "content": [
                    {
                        "type": "resource_link",
                        "uri": "mcp-resource://8/docs://7",
                        "name": "\ufffd",
                    }
                ],
                "structuredContent": {"\ufffd": 1},
            },
            id="half-an-emoji-beside-the-text",
        ),
        # What Python's json.dumps writes for a missing number.
        pytest.param(
            '{"content": [{"type": "text", "text": "ok", "_meta": {"cost": Infinity}}],'
            ' "structuredContent": {"mean": NaN, "sum": 1e999, "count": 2, "low": 0.5}}',
            {
                "content": [{"type": "text", "text": "ok", "_meta": {"cost": None}}],
                "structuredContent": {"mean": None, "sum": None, "count": 2, "low": 0.5},
            },
            id="numbers-json-cannot-write",
        ),
    ],
)
async def test_a_result_json_cannot_carry_is_repaired(client, store, upstream, result, told):
    upstream.result = result
    reply = await _call(client)
    assert upstream.ran == 1
    assert reply["result"] == {**told, "isError": False}


@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize(
    ("result", "reason"),
    [
        pytest.param(
            {"content": [{"type": "image", "data": "a" * 2097153, "mimeType": "image/png"}]},
            "the server returned binary content larger than the platform limit",
            id="too-large",
        ),
        pytest.param(
            {"content": [{"type": "resource", "resource": {"uri": "docs://7"}}]},
            "the server returned resource content without text or a blob",
            id="malformed",
        ),
    ],
)
async def test_a_result_that_cannot_be_passed_on_still_says_the_tool_ran(
    client, store, upstream, result, reason, failed
):
    upstream.result = json.dumps({**result, "isError": failed})
    reply = await _call(client)
    assert upstream.ran == 1
    assert reply["result"]["content"] == [
        {"type": "text", "text": f"The tool ran, but its result is left out: {reason}."}
    ]
    assert reply["result"]["isError"] is failed


_TEXT = {"type": "text", "text": "Page title: Orders"}


def _picture(size: int) -> dict[str, str]:
    return {"type": "image", "data": "a" * size, "mimeType": "image/png"}


def _missing(reason: str) -> dict[str, str]:
    return {"type": "text", "text": f"A part of this answer is left out: {reason}."}


@pytest.mark.parametrize(
    ("result", "told"),
    [
        # A usual PNG of a web page is 600 KB.
        pytest.param(
            {"content": [_TEXT, _picture(800_000)]},
            {"content": [_TEXT, _picture(800_000)]},
            id="screenshot",
        ),
        pytest.param(
            {"content": [_picture(2_097_153), _TEXT]},
            {
                "content": [
                    _missing("the server returned binary content larger than the platform limit"),
                    _TEXT,
                ]
            },
            id="too-large-a-picture",
        ),
        pytest.param(
            {"content": [_TEXT, {"type": "resource", "resource": {"uri": "docs://7"}}]},
            {
                "content": [
                    _TEXT,
                    _missing("the server returned resource content without text or a blob"),
                ]
            },
            id="malformed-part",
        ),
        pytest.param(
            {"content": [_picture(2_097_153)], "structuredContent": {"title": "Orders"}},
            {
                "content": [
                    _missing("the server returned binary content larger than the platform limit"),
                    {"type": "text", "text": '{"title": "Orders"}'},
                ],
                "structuredContent": {"title": "Orders"},
            },
            id="too-large-a-picture-with-its-data",
        ),
        # What the Python SDK sends for a tool that returns a string: the text twice.
        pytest.param(
            {
                "content": [{"type": "text", "text": "x" * 2048}],
                "structuredContent": {"result": "x" * 2048},
            },
            {
                "content": [
                    {"type": "text", "text": "x" * 1024, "truncated": True},
                    _missing(
                        "the server returned structured content larger than the platform limit"
                    ),
                ]
            },
            id="long-text-twice",
        ),
    ],
)
async def test_a_part_that_cannot_be_passed_on_leaves_the_others(
    client, store, upstream, result, told
):
    upstream.result = json.dumps(result)
    reply = await _call(client)
    assert upstream.ran == 1
    assert reply["result"] == {**told, "isError": False}


async def test_as_many_pictures_as_one_message_holds_are_passed_on(client, store, upstream):
    content = [_picture(1_000_000)] * 4 + [_TEXT]
    upstream.result = json.dumps({"content": content})
    reply = await _call(client)
    assert reply["result"]["content"] == content


async def test_an_answer_of_too_many_values_still_says_the_tool_ran(client, store, upstream):
    upstream.result = json.dumps({"structuredContent": {"rows": [0] * 250_000}})
    reply = await _call(client)
    assert upstream.ran == 1
    (block,) = reply["result"]["content"]
    reason = "this message holds more than 250,000 JSON values"
    assert block["text"] == f"The tool ran, but its result is left out: {reason}."


@pytest.mark.parametrize(
    ("streams", "size", "reason"),
    [
        pytest.param(
            False,
            MAX_RESPONSE_BYTES,
            "this server sent more data than the platform will read for one request",
            id="body",
        ),
        pytest.param(True, MAX_EVENT_BYTES, "the server sent an oversized SSE event", id="event"),
    ],
)
async def test_an_answer_of_too_many_bytes_still_says_the_tool_ran(
    client, store, upstream, caplog, streams, size, reason
):
    upstream.streams = streams
    upstream.result = json.dumps({"content": [{"type": "text", "text": "x" * size}]})
    reply = await _call(client)
    assert upstream.ran == 1
    (block,) = reply["result"]["content"]
    assert block["text"] == f"The tool ran, but its result is left out: {reason}."
    assert caplog.messages.count("agent_mcp_result_left_out") == 1


async def test_a_web_search_snippet_cut_through_an_emoji_is_returned(client, store, monkeypatch):
    async def search(_arguments: Any, *, client: Any = None) -> dict[str, Any]:
        return {"organic": [{"snippet": "Released today \ud83d"}]}

    monkeypatch.setattr(mcp_relay.web_search, "configured", lambda: True)
    monkeypatch.setattr(mcp_relay.web_search, "search", search)
    response = await client.post(
        _HOST_URL,
        json=_rpc("tools/call", name="web_search", arguments={"query": "release"}),
        headers=_auth(),
    )
    (block,) = response.json()["result"]["content"]
    assert json.loads(block["text"]) == {"organic": [{"snippet": "Released today \ufffd"}]}

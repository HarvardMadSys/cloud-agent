"""A tool call that ran is reported as having run, whatever its result holds.

The real protocol host stands before a stateless server that answers as told. An
agent that is told a write failed repeats it, and the write happens twice.
"""

from __future__ import annotations

import base64
import io
import json
import random
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from PIL import Image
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
from cloud_agent.mcp.host import MAX_CONTENT_BYTES, HostLimits, McpHost
from cloud_agent.mcp.jsonrpc import MAX_MESSAGE_BYTES
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.pictures import MAX_PICTURE_BYTES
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
        self.host: McpHost

    def limits(self, max_content_bytes: int) -> None:
        """Bound what the relay passes on of a result."""
        self.host._limits = HostLimits(max_content_bytes=max_content_bytes)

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
        limits=HostLimits(max_content_bytes=1024),
    )
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    server.host = built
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
            {"content": [{"type": "image", "data": "a" * 2048, "mimeType": "image/png"}]},
            "the server returned binary content larger than the platform limit; "
            "ask for a smaller picture, or for a part of the page",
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


_TOO_LARGE = (
    "the server returned binary content larger than the platform limit; "
    "ask for a smaller picture, or for a part of the page"
)


def _missing(reason: str) -> dict[str, str]:
    return {"type": "text", "text": f"A part of this answer is left out: {reason}."}


@pytest.mark.parametrize(
    ("result", "told"),
    [
        pytest.param(
            {"content": [_picture(2048), _TEXT]},
            {
                "content": [
                    _missing(_TOO_LARGE),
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
            {"content": [_picture(2048)], "structuredContent": {"title": "Orders"}},
            {
                "content": [
                    _missing(_TOO_LARGE),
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


def _screenshot(width: int, height: int, rows: int) -> dict[str, str]:
    """A PNG with ``rows`` rows of a photograph, which PNG cannot make smaller."""
    pixels = random.Random(1).randbytes(3 * width * rows) + b"\xf0" * (3 * width * (height - rows))
    output = io.BytesIO()
    Image.frombytes("RGB", (width, height), pixels).save(output, "PNG", compress_level=1)
    return {**_picture(0), "data": base64.b64encode(output.getvalue()).decode()}


def _pixels(block: dict[str, str]) -> tuple[int, int]:
    with Image.open(io.BytesIO(base64.b64decode(block["data"]))) as picture:
        assert Image.MIME[picture.format or ""] == block["mimeType"]
        return picture.size


async def test_a_large_picture_is_made_smaller_and_a_usual_one_left_alone(client, store, upstream):
    usual, large = _screenshot(1280, 800, 40), _screenshot(1280, 800, 200)
    assert len(usual["data"]) < MAX_PICTURE_BYTES < 1_000_000 < len(large["data"])
    upstream.limits(MAX_CONTENT_BYTES)
    upstream.result = json.dumps({"content": [_TEXT, usual, large]})
    text, first, second = (await _call(client))["result"]["content"]
    assert (text, first) == (_TEXT, usual)
    assert _pixels(second) == (1280, 800) and len(second["data"]) <= MAX_PICTURE_BYTES


async def test_pictures_larger_together_than_one_message_arrive(client, store, upstream):
    """Three of a screen with twice the pixels: 7 MB, of which each part is small enough."""
    upstream.limits(MAX_CONTENT_BYTES)
    picture = _screenshot(2560, 1600, 230)
    upstream.result = json.dumps({"content": [picture] * 3 + [_TEXT]})
    assert MAX_MESSAGE_BYTES < len(upstream.result) < MAX_RESPONSE_BYTES
    content = (await _call(client))["result"]["content"]
    assert [block["type"] for block in content] == ["image", "text"] * 3 + ["text"]
    assert _pixels(content[0]) == (2000, 1250)
    assert content[1]["text"].startswith(
        "This picture was reduced from 2560 by 1600 pixels to 2000"
    )
    assert content[-1] == _TEXT


async def test_the_parts_passed_on_stay_within_one_message(client, store, upstream):
    upstream.limits(MAX_CONTENT_BYTES)
    long = {"type": "text", "text": "x" * 500_000}
    upstream.result = json.dumps({"content": [long] * 10 + [_TEXT]})
    reply = await _call(client)
    missing = _missing("the whole result is larger than the platform limit")
    assert reply["result"]["content"] == [long] * 8 + [missing] * 2 + [_TEXT]
    assert len(json.dumps(reply)) < MAX_MESSAGE_BYTES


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
        pytest.param(
            True,
            MAX_RESPONSE_BYTES,
            "this server sent more data than the platform will read for one request",
            id="event",
        ),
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

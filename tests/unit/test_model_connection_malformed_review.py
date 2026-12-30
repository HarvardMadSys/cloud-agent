"""Malformed upstream streams are failed checks, never owner-facing server errors."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from cloud_agent.application.models.model_connection_check import check_connection, discover_models
from cloud_agent.application.models.model_connection_stream import sse_events

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


async def _public_address(_host: str, _port: int) -> list[str]:
    return ["8.8.8.8"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("protocol", "payload"),
    [
        ("chat_completions", {"choices": 1}),
        ("chat_completions", {"choices": [{"delta": {"tool_calls": 1}}]}),
        ("chat_completions", {"choices": [{"finish_reason": []}]}),
        ("responses", {"type": []}),
        ("anthropic_messages", {"type": "message_delta", "delta": {"stop_reason": ["end_turn"]}}),
        ("anthropic_messages", {"type": "message_delta", "delta": {"stop_reason": {"a": 1}}}),
        ("anthropic_messages", {"type": "message_delta", "delta": {"stop_reason": 7}}),
    ],
)
async def test_malformed_stream_is_a_failed_check(protocol: str, payload: dict[str, Any]) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n",
        )

    # A Messages answer has to begin before any of it is read.
    began = [{"type": "message_start", "message": {}}] if protocol == "anthropic_messages" else []
    events = [*began, payload]
    result = await check_connection(
        base_url="https://provider.example/custom",
        api_key="fake-test-key-not-a-credential",
        protocol=protocol,
        model="test-model",
        resolve=_public_address,
        transport=httpx.MockTransport(respond),
    )
    assert result.status != "supported"


@pytest.mark.asyncio
async def test_invalid_upstream_encoding_is_a_failed_check() -> None:
    chunks_read: list[bytes] = []

    class EncodedStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            chunks_read.append(b"invalid-gzip-stream")
            yield chunks_read[-1]

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "content-encoding": "gzip"},
            stream=EncodedStream(),
        )

    result = await check_connection(
        base_url="https://provider.example/custom",
        api_key="fake-test-key-not-a-credential",
        protocol="chat_completions",
        model="test-model",
        resolve=_public_address,
        transport=httpx.MockTransport(respond),
    )
    assert result.status != "supported"
    assert not chunks_read, "compressed responses must be refused before decoding allocates memory"


@pytest.mark.asyncio
async def test_invalid_protected_network_setting_refuses_the_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "8.8.8.0/invalid-mask")

    def respond(_request: httpx.Request) -> httpx.Response:
        pytest.fail("a malformed protected-network policy must not allow an upstream call")

    result = await check_connection(
        base_url="https://provider.example/custom",
        api_key="fake-test-key-not-a-credential",
        protocol="chat_completions",
        model="test-model",
        resolve=_public_address,
        transport=httpx.MockTransport(respond),
    )
    assert result.status == "failed"
    assert result.category == "blocked_address"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("item", "category"),
    [
        ('{"type":"reasoning","score":NaN}', "invalid_response"),
        ('{"type":"reasoning","x":' + "[" * 60_000 + "]" * 60_000 + "}", "not_streaming"),
    ],
    ids=["not-json", "deep"],
)
async def test_an_answer_that_cannot_be_sent_back_is_a_failed_check(
    item: str, category: str
) -> None:
    result = await check_connection(
        base_url="https://provider.example/custom",
        api_key="fake-test-key-not-a-credential",
        protocol="responses",
        model="test-model",
        resolve=_public_address,
        transport=httpx.MockTransport(lambda request: _tool_call_with(request, item)),
    )
    assert (result.status, result.category) == ("unsupported", category)


_TOO_DEEP = "[" * 60_000 + "]" * 60_000
_CALL = {"name": "cloud_agent_check", "arguments": _TOO_DEEP}
_BLOCK = {"type": "tool_use", "id": "call_1", "name": "cloud_agent_check"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("protocol", "events"),
    [
        (
            "chat_completions",
            [
                {"choices": [{"delta": {"tool_calls": [{"id": "call_1", "function": _CALL}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ],
        ),
        (
            "responses",
            [
                {
                    "type": "response.output_item.done",
                    "item": {"type": "function_call", "call_id": "call_1", **_CALL},
                },
                {"type": "response.completed", "response": {"status": "completed"}},
            ],
        ),
        (
            "anthropic_messages",
            [
                {"type": "message_start", "message": {}},
                {"type": "content_block_start", "index": 0, "content_block": _BLOCK},
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": _TOO_DEEP},
                },
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
                {"type": "message_stop"},
            ],
        ),
    ],
    ids=["chat", "responses", "messages"],
)
async def test_arguments_nested_too_deep_to_read_are_wrong_arguments(
    protocol: str, events: list[dict[str, Any]]
) -> None:
    answer = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    result = await check_connection(
        base_url="https://provider.example/custom",
        api_key="fake-test-key-not-a-credential",
        protocol=protocol,
        model="test-model",
        resolve=_public_address,
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200, headers={"content-type": "text/event-stream"}, text=answer
            )
        ),
    )
    assert (result.status, result.category) == ("unsupported", "wrong_tool_arguments")


@pytest.mark.asyncio
async def test_half_a_surrogate_pair_goes_back_as_it_came() -> None:
    sent: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return _tool_call_with(request, '{"type":"reasoning","summary":[{"text":"cut \\ud83d"}]}')

    await check_connection(
        base_url="https://provider.example/custom",
        api_key="fake-test-key-not-a-credential",
        protocol="responses",
        model="test-model",
        resolve=_public_address,
        transport=httpx.MockTransport(respond),
    )
    assert len(sent) == 2 and b"cut \\ud83d" in sent[1]


def _tool_call_with(request: httpx.Request, item: str) -> httpx.Response:
    """The tool call a first request asks for, after ``item`` in the same answer."""
    body = json.loads(request.content)
    call = {
        "type": "function_call",
        "call_id": "call_1",
        "name": body["tools"][0]["name"],
        "arguments": json.dumps({"value": body["input"][0]["content"].split('"')[1]}),
    }
    events = [
        f'{{"type":"response.output_item.done","item":{one}}}' for one in (item, json.dumps(call))
    ]
    events.append('{"type":"response.completed","response":{"status":"completed"}}')
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text="".join(f"data: {event}\n\n" for event in events),
    )


@pytest.mark.asyncio
async def test_a_long_listing_is_not_cut() -> None:
    ids = [f"vendor/model-{number}" for number in range(700)]
    listed = await discover_models(
        base_url="https://provider.example/v1",
        api_key="fake-test-key-not-a-credential",
        resolve=_public_address,
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"data": [{"id": name} for name in ids]})
        ),
    )
    assert listed == ids


@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_stream_of_newlines_is_read_in_one_pass() -> None:
    """Every request shares the event loop that reads it, and the provider chooses the lines."""
    body = ("\n" * 400_000 + "\U0001f600").encode()
    response = httpx.Response(200)

    async def chunks() -> AsyncIterator[bytes]:
        yield body

    began = time.process_time()
    events = [event async for event in sse_events(response, chunks())]
    assert events == []
    assert time.process_time() - began < 1


@pytest.mark.asyncio
async def test_a_line_that_arrives_in_pieces_is_one_line() -> None:
    body = 'data: {"a": "\u00e9"}\r\n\ndata: [DONE]\ndata: {"cut": 1}'.encode()

    async def chunks() -> AsyncIterator[bytes]:
        for at in range(len(body)):
            yield body[at : at + 1]

    events = [event async for event in sse_events(httpx.Response(200), chunks())]
    assert events == [{"a": "\u00e9"}, None]

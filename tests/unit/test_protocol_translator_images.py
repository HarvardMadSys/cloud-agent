"""A Chat Completions model that reads no images, and a conversation that holds one."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_protocol_translator import (
    _TOKEN,
    _binding,
    _body,
    _call,
    _chunk,
    _path,
    _serve,
    _sse,
    upstream,  # noqa: F401
)

_PNG = "iVBORw0KGgo="
_NO_IMAGES = "This model does not support image input."
_LEFT_OUT = "[An image was left out here: this model does not read images.]"


@pytest.fixture(params=["anthropic_messages", "responses"])
def bridge(request, upstream):  # noqa: F811
    binding = _binding(request.param)
    server, port = _serve(binding)
    yield binding, port
    server.shutdown()
    server.server_close()


def _with_image(client: str) -> dict[str, Any]:
    """The rest of a request after the agent opened a picture."""
    if client == "responses":
        url = f"data:image/png;base64,{_PNG}"
        picture = [{"type": "input_image", "image_url": url}]
        call = {"type": "function_call", "call_id": "c1", "name": "view_image", "arguments": "{}"}
        output = {"type": "function_call_output", "call_id": "c1", "output": picture}
        return {"input": [{"role": "user", "content": "look"}, call, output]}
    source = {"type": "base64", "media_type": "image/png", "data": _PNG}
    use = {"type": "tool_use", "id": "c1", "name": "Read", "input": {}}
    result = {
        "type": "tool_result",
        "tool_use_id": "c1",
        "content": [{"type": "image", "source": source}],
    }
    return {
        "messages": [
            {"role": "user", "content": "look"},
            {"role": "assistant", "content": [use]},
            {"role": "user", "content": [result]},
        ]
    }


def _ask(bridge, **changes: Any) -> tuple[int, str]:
    binding, port = bridge
    return _call(port, _path(binding), token=_TOKEN, body=_body(binding, **changes))


def _look(bridge) -> tuple[int, str]:
    return _ask(bridge, **_with_image(bridge[0].client))


def _provider(upstream, refuses, *, status: int = 400):  # noqa: F811
    """Refuse a request with the text that ``refuses`` gives for it, else answer."""

    def respond(handler, body):
        message = refuses(_PNG in json.dumps(body))
        if message is None:
            upstream.stream(handler, _sse(_chunk("hi"), _chunk(None, "stop")))
            return
        data = json.dumps({"error": {"message": message}}).encode()
        handler.send_response(status)
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    upstream.respond = respond


def _held_images(upstream) -> list[bool]:  # noqa: F811
    return [_PNG in json.dumps(request["body"]) for request in upstream.requests]


@pytest.mark.parametrize("status", [400, 404, 422, 500])
def test_a_text_only_model_goes_on_without_the_image(upstream, bridge, status):  # noqa: F811
    _provider(upstream, lambda held: _NO_IMAGES if held else None, status=status)
    answered, text = _look(bridge)
    assert answered == 200 and "hi" in text
    assert _held_images(upstream) == [True, False]
    messages = upstream.requests[-1]["body"]["messages"]
    assert _LEFT_OUT in messages[-1]["content"]
    (tool,) = [message for message in messages if message["role"] == "tool"]
    assert "left out here" in tool["content"] and "next message" not in tool["content"]
    assert all(isinstance(message.get("content") or "", str) for message in messages)
    # From now on the images are left out at once.
    assert _look(bridge)[0] == 200
    assert _held_images(upstream) == [True, False, False]


@pytest.mark.parametrize(
    "refusal",
    [
        "Unsupported value for 'temperature'.",
        "Cannot process image at index 0.",
        "Image inputs are not supported in JSON mode",
    ],
)
def test_another_refusal_costs_a_model_no_image(upstream, bridge, refusal):  # noqa: F811
    problem = [refusal]
    _provider(upstream, lambda _held: problem[0] if problem else None)
    assert _look(bridge)[0] == 400
    assert _held_images(upstream) == [True]
    problem.clear()
    assert _look(bridge)[0] == 200
    assert _held_images(upstream) == [True, True]


def test_nothing_is_remembered_when_the_second_request_is_refused_too(upstream, bridge):  # noqa: F811
    problem = [_NO_IMAGES]
    _provider(upstream, lambda _held: problem[0] if problem else None)
    status, text = _look(bridge)
    assert status == 400 and "answered HTTP 400" in text
    assert _held_images(upstream) == [True, False]
    problem.clear()
    assert _look(bridge)[0] == 200
    assert _held_images(upstream) == [True, False, True]


def test_nothing_is_remembered_when_the_second_answer_breaks_off(upstream, bridge):  # noqa: F811
    def respond(handler, body):
        if _PNG in json.dumps(body):
            data = json.dumps({"error": {"message": _NO_IMAGES}}).encode()
            handler.send_response(400)
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
        else:
            upstream.stream(handler, _sse(_chunk("hi"), done=False))

    upstream.respond = respond
    _look(bridge)
    _look(bridge)
    assert _held_images(upstream) == [True, False, True, False]


def test_a_request_without_an_image_is_never_sent_again(upstream, bridge):  # noqa: F811
    _provider(upstream, lambda _held: _NO_IMAGES)
    assert _ask(bridge)[0] == 400
    assert len(upstream.requests) == 1

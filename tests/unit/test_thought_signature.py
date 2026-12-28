"""A tool call that Google signed goes back signed, from every CLI, and from no other provider.

Gemini 3 and later refuse a tool's result when a call since the last user text comes back
without its ``extra_content`` (ai.google.dev/gemini-api/docs/thought-signatures).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.support.provider_shapes import provider_shapes
from tests.unit.test_output_limit import _script, needs_node
from tests.unit.test_protocol_translator import _sse, upstream  # noqa: F401
from tests.unit.test_reasoning_sent_back import (
    _ARGUMENTS,
    _FIRST,
    _SECOND,
    _THIRD,
    _part,
    _tool_call,
    cli,  # noqa: F401
)

_SIGNED = {"google": {"thought_signature": "c2lnbmF0dXJl"}}
_PLACEHOLDER = {"google": {"thought_signature": "skip_thought_signature_validator"}}
_REFUSAL = [
    {
        "error": {
            "code": 400,
            "message": "Function call is missing a thought_signature in functionCall parts. This "
            "is required for tools to work correctly.",
            "status": "INVALID_ARGUMENT",
        }
    }
]


def _signed_call() -> list[dict[str, Any]]:
    """An answer with two calls, of which Google signs the first."""
    first = _tool_call("Bash", _ARGUMENTS)["tool_calls"][0]
    second = {**first, "index": 1, "id": "c2"}
    calls = [{**first, "extra_content": _SIGNED}, second]
    return [_part({"tool_calls": calls}), _part({}, "tool_calls")]


def _extras(body: dict[str, Any]) -> list[Any]:
    """The signature of each call since the last user text."""
    messages = body["messages"]
    last = max(at for at, message in enumerate(messages) if message["role"] == "user")
    calls = [call for message in messages[last:] for call in message.get("tool_calls") or []]
    return [call.get("extra_content") for call in calls]


def _google(upstream) -> None:  # noqa: F811
    def respond(handler, body):
        extras = _extras(body)
        if extras and not extras[0]:
            data = json.dumps(_REFUSAL).encode()
            handler.send_response(400)
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
        elif extras:
            upstream.stream(handler, _sse(_part({"content": "done"}, "stop")))
        else:
            upstream.stream(handler, _sse(*_signed_call()))

    upstream.respond = respond


def test_a_signed_call_goes_back_signed(upstream, cli) -> None:  # noqa: F811
    _google(upstream)
    assert cli.ask(*_FIRST)[0] == 200
    status, text = cli.ask(*_SECOND)
    assert status == 200 and "done" in text
    assert [_extras(request["body"]) for request in upstream.requests] == [[], [_SIGNED]]


def test_a_signature_that_is_lost_is_replaced_once_refused(upstream, cli) -> None:  # noqa: F811
    _google(upstream)
    assert cli.ask(*_FIRST)[0] == 200
    cli.restart()
    for _ in range(2):
        assert cli.ask(*_SECOND)[0] == 200
    extras = [_extras(request["body"]) for request in upstream.requests]
    assert extras == [[], [None], [_PLACEHOLDER], [_PLACEHOLDER]]


@pytest.mark.parametrize("shape", provider_shapes("Bash"))
def test_a_provider_that_signs_nothing_never_sees_the_field(upstream, cli, shape) -> None:  # noqa: F811
    payloads = provider_shapes("Bash")[shape]
    upstream.respond = lambda handler, _body: upstream.stream(handler, _sse(*payloads))
    for turns in (_FIRST, _SECOND, _THIRD):
        assert cli.ask(*turns)[0] == 200
    assert len(upstream.requests) == 3
    assert "extra_content" not in json.dumps([request["body"] for request in upstream.requests])


# -- OpenCode, Kilo and pi: the script their wrappers load ---------------------------------


def _bodies(model: str) -> tuple[dict[str, Any], dict[str, Any]]:
    calls = _tool_call("Bash", _ARGUMENTS)["tool_calls"]
    user = {"role": "user", "content": "go"}
    result = {"role": "tool", "tool_call_id": "c1", "content": "one"}
    answer = {"role": "assistant", "content": None, "tool_calls": calls}
    return (
        {"model": model, "messages": [user]},
        {"model": model, "messages": [user, answer, result]},
    )


def _unsigned(body: dict[str, Any]) -> Any:
    return _REFUSAL if None in _extras(body)[:1] else None


@needs_node
def test_the_script_gives_the_signature_back() -> None:
    stream = _sse(*_signed_call())
    answers, received = _script(_unsigned, *_bodies("gemini-3-pro"), answer=stream)
    # The CLI reads the answer as it came.
    assert answers == [[200, stream.decode()]] * 2
    assert [_extras(body) for body in received] == [[], [_SIGNED]]


@needs_node
def test_the_script_replaces_a_signature_that_is_lost_once_refused() -> None:
    _first, second = _bodies("gemini-3-pro")
    answers, received = _script(_unsigned, second, second)
    assert answers == [[200, "ok"]] * 2
    assert [_extras(body) for body in received] == [[None], [_PLACEHOLDER], [_PLACEHOLDER]]


@needs_node
@pytest.mark.parametrize("shape", provider_shapes("Bash"))
@pytest.mark.parametrize("model", ["m", "gemini-2.5-pro"])
def test_the_script_changes_nothing_for_a_provider_that_signs_nothing(shape, model) -> None:
    bodies = _bodies(model)
    stream = _sse(*provider_shapes("Bash")[shape])
    answers, received = _script(lambda _body: None, *bodies, answer=stream)
    assert received == list(bodies)
    assert answers == [[200, stream.decode()]] * 2

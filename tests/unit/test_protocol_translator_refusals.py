"""What the CLI gets when its Chat Completions provider refuses a request."""

from __future__ import annotations

import http.client
import json
import time
from email.utils import formatdate
from typing import Any

import pytest
from tests.unit.test_protocol_translator import (
    _KEY,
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

from cloud_agent_host.loopback import protocol_translator

_FULL = {
    "error": {
        "message": "This model's maximum context length is 65536 tokens. However, your messages "
        f"resulted in 70211 tokens. The request had the key {_KEY}.",
        "type": "invalid_request_error",
        "code": "context_length_exceeded",
    }
}


@pytest.fixture(params=["anthropic_messages", "responses"])
def bridge(request, upstream):  # noqa: F811
    binding = _binding(request.param)
    server, port = _serve(binding)
    yield binding, port
    server.shutdown()
    server.server_close()


def _refuse(status: int, body: Any, headers: dict[str, str] | None = None):
    def respond(handler, _body):
        data = json.dumps(body).encode()
        handler.send_response(status)
        for name, value in (headers or {}).items():
            handler.send_header(name, value)
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    return respond


def _ask(bridge, **changes: Any) -> tuple[int, str]:
    binding, port = bridge
    return _call(port, _path(binding), token=_TOKEN, body=_body(binding, **changes))


def _retry_after(bridge, status: int = 429, **changes: Any) -> str | None:
    binding, port = bridge
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"content-type": "application/json", "authorization": f"Bearer {_TOKEN}"}
    body = json.dumps(_body(binding, **changes))
    connection.request("POST", _path(binding), body=body, headers=headers)
    response = connection.getresponse()
    response.read()
    assert response.status == status
    return response.getheader("retry-after")


@pytest.mark.parametrize("status", [400, 413, 422])
def test_a_full_context_reaches_the_cli_in_its_own_words(upstream, bridge, status):  # noqa: F811
    upstream.respond = _refuse(status, _FULL)
    answered, text = _ask(bridge)
    error = json.loads(text)["error"]
    assert answered == 400
    assert error["type"] == "invalid_request_error"
    if bridge[0].client == "responses":
        assert error["code"] == "context_length_exceeded"
    else:
        assert error["message"] == "prompt is too long: 70211 tokens > 65536 maximum"
    assert _KEY not in text


def test_a_full_context_in_an_answer_that_is_not_streamed_is_refused(upstream, bridge):  # noqa: F811
    """Claude Code asks so after a stream that broke off."""
    upstream.respond = _refuse(200, _FULL)
    status, text = _ask(bridge, stream=False)
    assert status == 400
    assert "prompt is too long: 70211" in text or "context_length_exceeded" in text
    assert _KEY not in text


def test_claude_code_gets_a_refusal_for_a_full_context_said_as_the_answer_begins(upstream):  # noqa: F811
    """It summarizes the conversation only when the request itself was refused."""
    binding = _binding("anthropic_messages")
    server, port = _serve(binding)
    try:
        upstream.respond = lambda handler, _body: upstream.stream(handler, _sse(_FULL))
        status, text = _ask((binding, port))
        assert status == 400
        assert "prompt is too long: 70211 tokens > 65536 maximum" in text

        # Later, the answer has begun and can only end as failed.
        late = _sse(_chunk("hi"), _FULL)
        upstream.respond = lambda handler, _body: upstream.stream(handler, late)
        status, text = _ask((binding, port))
        assert status == 200
        assert "event: error" in text and "message_stop" not in text
    finally:
        server.shutdown()
        server.server_close()


_WORKING = b": OPENROUTER PROCESSING\n\n"
_ROLE = {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}


@pytest.mark.parametrize(
    "before",
    [_WORKING, _WORKING * 5, _sse({"choices": []}, _ROLE, done=False), b"event: x\n\n" + _WORKING],
    ids=["comment", "comments", "empty-chunks", "event-line"],
)
def test_claude_code_gets_a_refusal_when_comments_come_before_the_error(upstream, before):  # noqa: F811
    binding = _binding("anthropic_messages")
    server, port = _serve(binding)
    try:
        upstream.respond = lambda handler, _body: upstream.stream(handler, before + _sse(_FULL))
        status, text = _ask((binding, port))
        assert status == 400 and "prompt is too long: 70211 tokens > 65536" in text
        whole = before + _sse(_chunk("hi"), _chunk(None, "stop"))
        upstream.respond = lambda handler, _body: upstream.stream(handler, whole)
        status, text = _ask((binding, port))
        assert status == 200 and '"hi"' in text and "message_stop" in text
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("before", "limit"),
    [
        (_sse(_chunk("hi"), done=False), 30.0),
        (_WORKING * 2, 0.0),
        (_sse(_ROLE, done=False), 0.3),
        (b"", 0.3),
    ],
    ids=["first-word", "comments-past-the-limit", "a-role-and-silence", "silence"],
)
def test_a_begun_answer_is_not_held_back(upstream, monkeypatch, before, limit):  # noqa: F811
    monkeypatch.setattr(protocol_translator, "OPENING_S", limit)
    binding = _binding("anthropic_messages")
    server, port = _serve(binding)

    def slow(handler, _body):
        upstream.stream(handler, before, hold_open=1.5)

    try:
        upstream.respond = slow
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"content-type": "application/json", "authorization": f"Bearer {_TOKEN}"}
        body = json.dumps(_body(binding))
        started = time.monotonic()
        connection.request("POST", _path(binding), body=body, headers=headers)
        assert connection.getresponse().status == 200
        assert time.monotonic() - started < 1.0
        connection.close()

        # What comes after the beginning is still the answer, and an error still fails it.
        for late, end in ((_sse(_chunk("hi"), _chunk(None, "stop")), "message_stop"), (_FULL, "")):

            def pause(handler, _body, late=late):
                handler.send_response(200)
                handler.end_headers()
                handler.wfile.write(before)
                handler.wfile.flush()
                time.sleep(0.6)
                handler.wfile.write(late if isinstance(late, bytes) else _sse(late))
                handler.close_connection = True

            upstream.respond = pause
            status, text = _ask((binding, port))
            assert status == 200 and text.count("HTTP/1.1") == 0
            assert (end or "event: error") in text
    finally:
        server.shutdown()
        server.server_close()


def test_another_refusal_stays_what_it_is(upstream, bridge):  # noqa: F811
    message = f"Invalid value for 'temperature'. Your key is {_KEY}."
    upstream.respond = _refuse(400, {"error": {"message": message, "code": "invalid_value"}})
    status, text = _ask(bridge)
    assert status == 400
    assert "The model provider answered HTTP 400." in text
    assert "temperature" not in text and _KEY not in text and "context" not in text


def test_a_refusal_whose_text_never_ends_does_not_hold_the_cli(upstream, bridge, monkeypatch):  # noqa: F811
    monkeypatch.setattr(protocol_translator, "REFUSAL_TIMEOUT_S", 0.5)

    def trickle(handler, _body):
        handler.send_response(400)
        handler.send_header("content-length", "100000")
        handler.end_headers()
        try:
            for _ in range(80):
                handler.wfile.write(b" ")
                handler.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass
        handler.close_connection = True

    upstream.respond = trickle
    started = time.monotonic()
    status, text = _ask(bridge)
    assert time.monotonic() - started < 4.0
    assert status == 400 and "answered HTTP 400" in text


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"retry-after": "7"}, "7"),
        ({"retry-after": "1.2"}, "2"),
        ({"retry-after-ms": "1500"}, "2"),
        ({"retry-after": "0"}, "1"),
        ({"retry-after": "-5"}, "1"),
        ({}, None),
        ({"retry-after": "soon"}, None),
        ({"retry-after": "nan"}, None),
        ({"retry-after": "1e999"}, None),
        ({"retry-after": formatdate(0, usegmt=True)}, "1"),
    ],
)
def test_the_cli_hears_when_to_try_again(upstream, bridge, headers, expected):  # noqa: F811
    if expected is None and bridge[0].client == "responses":
        # Claude Code has waits of its own. Codex would fail the turn.
        expected = "1"
    upstream.respond = _refuse(429, {"error": {"message": "slow down"}}, headers)
    assert _retry_after(bridge) == expected


def test_a_date_to_try_again_becomes_the_seconds_until_then(upstream, bridge):  # noqa: F811
    until = formatdate(time.time() + 30, usegmt=True)
    upstream.respond = _refuse(429, {"error": {}}, {"retry-after": until})
    assert 25 <= int(_retry_after(bridge) or 0) <= 30


def test_codex_is_not_told_to_wait_for_hours(upstream, bridge):  # noqa: F811
    """It would wait them out without a word; Claude Code fails the turn by itself."""
    upstream.respond = _refuse(429, {"error": {}}, {"retry-after": "7200"})
    expected = None if bridge[0].client == "responses" else "7200"
    assert _retry_after(bridge) == expected


@pytest.mark.parametrize("status", [500, 502, 503, 529])
def test_codex_keeps_its_own_waits_at_a_server_error(upstream, bridge, status):  # noqa: F811
    """It tries up to 42 times there, and would wait before each."""
    upstream.respond = _refuse(status, {"error": {}}, {"retry-after": "5"})
    expected = None if bridge[0].client == "responses" else "5"
    assert _retry_after(bridge, status) == expected


def _pass(server, seconds: float) -> None:
    requests = server.codex_waits._requests
    requests.update({key: (ends - seconds, tries) for key, (ends, tries) in requests.items()})


@pytest.mark.parametrize("headers", [{}, {"retry-after": "1"}, {"retry-after-ms": "200"}])
def test_codex_waits_longer_from_try_to_try(upstream, headers):  # noqa: F811
    """It tries five more times, so a second before each would be over in five."""
    server, port = _serve(binding := _binding("responses"))
    try:
        upstream.respond = _refuse(429, {"error": {"message": "slow down"}}, headers)
        waits = [_retry_after((binding, port)) for _ in range(6)]
        assert waits == ["1", "4", "9", "15", "20", None]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("code", ["insufficient_quota", "budget_exceeded"])
def test_codex_does_not_wait_for_a_quota_that_is_used_up(upstream, code):  # noqa: F811
    server, port = _serve(binding := _binding("responses"))
    try:
        refused = {"error": {"message": "check your plan", "type": code}}
        upstream.respond = _refuse(429, refused, {"retry-after": "5"})
        assert _retry_after((binding, port)) is None
    finally:
        server.shutdown()
        server.server_close()


def test_codex_waits_a_minute_in_all_for_one_answer(upstream):  # noqa: F811
    binding = _binding("responses")
    server, port = _serve(binding)
    slow_down = _refuse(429, {"error": {}}, {"retry-after": "25"})
    try:
        upstream.respond = slow_down
        waits = [_retry_after((binding, port)) for _ in range(3)]
        assert waits == ["25", "25", "25"], "time has not passed yet"
        _pass(server, 40)
        assert _retry_after((binding, port)) is None
        # Codex failed the turn at that. The next message has a minute of its own.
        assert _retry_after((binding, port)) == "25"
        # Another message has too, also when the owner stopped this one in its wait.
        _pass(server, 40)
        assert _retry_after((binding, port), input="and now this") == "25"
        # So has the same request much later,
        _pass(server, 100)
        assert _retry_after((binding, port)) == "25"
        # and one that was answered in between.
        _pass(server, 40)
        answer = _sse(_chunk("hi"), _chunk(None, "stop"))
        upstream.respond = lambda handler, _body: upstream.stream(handler, answer)
        assert _ask((binding, port))[0] == 200
        upstream.respond = slow_down
        assert _retry_after((binding, port)) == "25"
    finally:
        server.shutdown()
        server.server_close()

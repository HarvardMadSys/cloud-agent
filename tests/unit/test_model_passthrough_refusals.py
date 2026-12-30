"""What the request meter changes in a provider's refusal, so that the CLI tries again."""

from __future__ import annotations

import http.client
import json
import socket
import threading
from typing import Any

import pytest
from tests.unit.test_model_passthrough import _SERVE, _post, provider

from cloud_agent_host.loopback import model_passthrough
from cloud_agent_host.loopback.model_passthrough import PassthroughBinding, _PassthroughServer

__all__ = ["provider"]

_RESPONSES = "/provider.example/v1/responses"
_CHAT = "/provider.example/v1/chat/completions"
_MESSAGES = "/provider.example/v1/messages"
_SLOW_DOWN = b'{"error":{"message":"slow down","code":"rate_limit_exceeded"}}'


@pytest.fixture
def meter(provider, monkeypatch):
    monkeypatch.setattr(model_passthrough, "emit_record", lambda _line: True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    server = _PassthroughServer(sock, PassthroughBinding(host="provider.example", port=443))
    threading.Thread(target=server.serve_forever, kwargs=_SERVE, daemon=True).start()
    yield sock.getsockname()[1]
    server.shutdown()
    server.server_close()


def _refuse(status: int, body: bytes = _SLOW_DOWN, headers: dict[str, str] | None = None):
    def respond(handler: Any) -> None:
        handler.send_response(status)
        for name, value in (headers or {}).items():
            handler.send_header(name, value)
        handler.send_header("content-length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    return respond


def _ask(port: int, path: str, text: str = "hi") -> tuple[int, str | None, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    body = json.dumps({"model": "m", "input": [{"role": "user", "content": text}]}).encode()
    response, data = _post(connection, path, body)
    connection.close()
    assert len(response.headers.get_all("retry-after") or []) <= 1
    return response.status, response.getheader("retry-after"), data


@pytest.mark.parametrize("headers", [{}, {"retry-after": "1"}, {"retry-after-ms": "200"}])
def test_codex_is_told_to_wait_longer_from_try_to_try(meter, provider, headers):
    provider.respond = _refuse(429, headers=headers)
    answers = [_ask(meter, _RESPONSES) for _ in range(5)]
    assert [wait for _status, wait, _data in answers] == ["1", "4", "9", "15", "20"]
    assert {(status, data) for status, _wait, data in answers} == {(429, _SLOW_DOWN)}
    # Another request starts anew.
    assert _ask(meter, _RESPONSES, "and now this")[1] == "1"


def test_an_answered_request_starts_anew(meter, provider):
    """Codex sends it again when the answer broke off, which may be after the waits are over."""
    provider.respond = _refuse(429)
    assert [_ask(meter, _RESPONSES)[1] for _ in range(2)] == ["1", "4"]
    provider.respond = provider.stream
    assert _ask(meter, _RESPONSES)[0] == 200
    provider.respond = _refuse(429)
    assert _ask(meter, _RESPONSES)[1] == "1"


def test_a_request_that_cannot_be_read_gets_no_long_wait_either(meter, provider):
    connection = http.client.HTTPConnection("127.0.0.1", meter, timeout=10)
    for said, told in (("7200", None), ("1", "1"), ("1", "4")):
        provider.respond = _refuse(429, headers={"retry-after": said})
        response, _ = _post(connection, _RESPONSES, b"(\xb5/\xfd not JSON")
        assert response.getheader("retry-after") == told
    connection.close()


def test_codex_is_told_of_no_wait_longer_than_a_minute(meter, provider):
    """It would wait hours without a word; the other CLIs decide by themselves."""
    for said, told in (("30", "30"), ("7200", None)):
        provider.respond = _refuse(429, headers={"retry-after": said})
        assert _ask(meter, _RESPONSES, said)[1] == told
        assert _ask(meter, _CHAT, said)[1] == said


@pytest.mark.parametrize(
    "code", ["insufficient_quota", "exceeded_current_quota_error", "budget_exceeded"]
)
def test_codex_hears_of_a_used_up_quota_at_once(meter, provider, code):
    used_up = json.dumps({"error": {"message": "check your plan", "code": code}}).encode()
    provider.respond = _refuse(429, used_up, {"retry-after": "5"})
    assert _ask(meter, _RESPONSES) == (429, None, used_up)


def test_codex_is_given_no_wait_for_a_reason_that_cannot_be_read(meter, provider):
    provider.respond = _refuse(429, headers={"content-encoding": "br"})
    assert _ask(meter, _RESPONSES)[1] is None
    assert provider.requests[-1]["headers"]["accept-encoding"] == "identity"


def test_the_other_clis_have_waits_of_their_own(meter, provider):
    provider.respond = _refuse(429)
    assert _ask(meter, _CHAT)[1] is None
    assert _ask(meter, _MESSAGES)[1] is None


@pytest.mark.parametrize(
    ("status", "shown"), [(520, 502), (521, 502), (522, 504), (523, 502), (524, 504)]
)
def test_a_failed_proxy_has_a_status_pi_tries_again_at(meter, provider, status, shown):
    page = b"<!DOCTYPE html><html><title>unknown error</title></html>"
    provider.respond = _refuse(status, page)
    assert _ask(meter, _CHAT) == (shown, None, page)
    # The others try again at any of them.
    assert _ask(meter, _MESSAGES)[0] == _ask(meter, _RESPONSES)[0] == status


@pytest.mark.parametrize("status", [400, 401, 500, 503, 525, 529])
def test_any_other_status_stays(meter, provider, status):
    provider.respond = _refuse(status)
    assert _ask(meter, _CHAT)[0] == status


@pytest.mark.parametrize("status", [429, 503])
def test_pi_does_not_wait_for_hours(meter, provider, status):
    """Its library would, without a word; its own few tries are shown in the chat."""
    connection = http.client.HTTPConnection("127.0.0.1", meter, timeout=10)
    for said, told in (("30", "true"), ("7200", "false")):
        provider.respond = _refuse(status, headers={"retry-after": said, "x-should-retry": "true"})
        response, _ = _post(connection, _CHAT, b"{}")
        assert response.headers.get_all("x-should-retry") == [told]
        # OpenCode and Kilo decide by it.
        assert response.getheader("retry-after") == said
    connection.close()

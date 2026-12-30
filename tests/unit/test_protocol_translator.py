"""The member's loopback service and its launcher, against a local fake upstream."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.compat_cli import write_wrapper

from cloud_agent_host.loopback import protocol_translator as compat_server
from cloud_agent_host.loopback.loopback_service import LaunchError
from cloud_agent_host.loopback.model_request_log import ModelRequest
from cloud_agent_host.loopback.protocol_translator import Binding, _Server
from cloud_agent_host.member_setup.compat_helper import helper_archive
from cloud_agent_shared.model_request import read_model_request
from cloud_agent_shared.protocol_compat import (
    CATALOG_PLACEHOLDER,
    ORIGIN_PLACEHOLDER,
    TOKEN_PLACEHOLDER,
)
from cloud_agent_shared.protocol_compat.codex_models import CATALOG
from cloud_agent_shared.request_prefix import read_record

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_KEY = "fixture-upstream-key-0123456789"
#: Tokens as the control plane issues them; the service derives none itself.
_TOKEN = "a" * 64
_SIBLING = "b" * 64
#: How often a test's servers look for their shutdown: at the default half
#: second, stopping them took most of each test's time.
_POLL_S = 0.02


def _sse(*payloads: dict[str, Any], done: bool = True) -> bytes:
    body = b"".join(f"data: {json.dumps(p)}\n\n".encode() for p in payloads)
    return body + (b"data: [DONE]\n\n" if done else b"")


def _chunk(content: str | None = None, finish: str | None = None) -> dict[str, Any]:
    delta = {"content": content} if content is not None else {}
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


class _Upstream:
    """A plain-HTTP Chat provider whose answer each test scripts."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.respond = lambda handler, body: self.stream(
            handler, _sse(_chunk("hi"), _chunk(None, "stop"))
        )
        self.closed_by_client = threading.Event()
        self.connections: list[int] = []
        self.ended: list[int] = []
        self.changed = threading.Condition()
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                del args

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                upstream.requests.append(
                    {
                        "path": self.path,
                        "authorization": self.headers.get("authorization"),
                        "body": body,
                        "port": self.client_address[1],
                    }
                )
                upstream.respond(self, body)

        class Server(ThreadingHTTPServer):
            def process_request_thread(self, request: Any, client_address: Any) -> None:
                with upstream.changed:
                    upstream.connections.append(client_address[1])
                try:
                    super().process_request_thread(request, client_address)
                finally:
                    # Its socket is closed by now, whichever side ended it.
                    with upstream.changed:
                        upstream.ended.append(client_address[1])
                        upstream.changed.notify_all()

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(_POLL_S,), daemon=True).start()

    @staticmethod
    def stream(handler: BaseHTTPRequestHandler, data: bytes, *, hold_open: float = 0.0) -> None:
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.end_headers()
        handler.wfile.write(data)
        handler.wfile.flush()
        time.sleep(hold_open)
        handler.close_connection = True

    @staticmethod
    def keep(handler: BaseHTTPRequestHandler, data: bytes = b"") -> None:
        """Stream ``data`` (a finished answer by default), end it, and keep the connection."""
        data = data or _sse(_chunk("hi"), _chunk(None, "stop"))
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.send_header("transfer-encoding", "chunked")
        handler.end_headers()
        handler.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(data), data))
        handler.wfile.flush()

    def wait_until(self, seen: Callable[[], bool]) -> None:
        with self.changed:
            assert self.changed.wait_for(seen, timeout=10), "the provider never saw it"

    def ports(self) -> list[int]:
        """The connection each request so far came on."""
        return [request["port"] for request in self.requests]


@pytest.fixture
def upstream(monkeypatch):
    fake = _Upstream()

    def connect(host, port, timeout=None, context=None):
        assert (host, port) == ("provider.example", 443)
        return http.client.HTTPConnection("127.0.0.1", fake.port, timeout=timeout)

    monkeypatch.setattr(compat_server, "UPSTREAM_CONNECTION", connect)
    yield fake
    fake.server.shutdown()


def _binding(client: str, effort: str = "") -> Binding:
    env = {
        "AGENT_COMPAT_CLIENT": client,
        "AGENT_COMPAT_UPSTREAM_URL": "https://provider.example/prefix/v1",
        "AGENT_COMPAT_UPSTREAM_KEY": _KEY,
        "AGENT_COMPAT_MODEL": "m",
        "AGENT_COMPAT_TOKEN": _TOKEN,
    }
    if effort:
        env["AGENT_COMPAT_REASONING_EFFORT"] = effort
    return Binding.from_launch(env, ["cli"])


def _serve(binding: Binding):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    server = _Server(sock, binding)
    threading.Thread(target=server.serve_forever, args=(_POLL_S,), daemon=True).start()
    return server, sock.getsockname()[1]


@pytest.fixture(params=["responses"])
def service(request, upstream):
    binding = _binding(request.param)
    server, port = _serve(binding)
    yield binding, port
    server.shutdown()
    server.server_close()


def _path(binding: Binding) -> str:
    return "/v1/responses" if binding.client == "responses" else "/v1/messages"


def _body(binding: Binding, **changes: Any) -> dict[str, Any]:
    if binding.client == "responses":
        return {"model": "m", "input": "hi", "stream": True, **changes}
    return {
        "model": "m",
        "max_tokens": 10,
        "stream": True,
        "messages": [{"role": "user", "content": "hi"}],
        **changes,
    }


def _call(port: int, path: str, *, token: str | None, body: Any = None, method: str = "POST"):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"content-type": "application/json"}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    connection.request(method, path, body=data, headers=headers)
    response = connection.getresponse()
    return response.status, response.read().decode()


def test_only_this_members_token_is_accepted(service, upstream):
    binding, port = service
    token = _TOKEN
    assert _call(port, _path(binding), token=None, body=_body(binding))[0] == 401
    sibling = _SIBLING
    assert _call(port, _path(binding), token=sibling, body=_body(binding))[0] == 401
    assert _call(port, _path(binding), token=_KEY, body=_body(binding))[0] == 401
    # No other resource: unauthenticated callers learn nothing, the member gets 404.
    assert _call(port, "/v1/models", token=None, method="GET")[0] == 401
    assert _call(port, "/v1/models", token=token, method="GET")[0] == 404
    assert _call(port, "/v1/chat/completions", token=token, body=_body(binding))[0] == 404
    assert upstream.requests == []


def test_a_request_nested_past_what_json_follows_is_refused(service, upstream):
    binding, port = service
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(
        "POST",
        _path(binding),
        body=b"[" * 100_000,
        headers={"authorization": f"Bearer {_TOKEN}"},
    )
    assert connection.getresponse().status == 400
    assert upstream.requests == []


def test_a_request_goes_to_the_bound_upstream_with_the_key(service, upstream):
    binding, port = service
    status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
    assert status == 200
    (sent,) = upstream.requests
    assert sent["path"] == "/prefix/v1/chat/completions"
    assert sent["authorization"] == f"Bearer {_KEY}"
    assert sent["body"]["model"] == "m" and sent["body"]["stream"] is True
    assert ("response.completed" if binding.client == "responses" else "message_stop") in text
    assert _KEY not in text


def test_a_translated_request_is_measured_as_the_cli_sent_it(service, upstream, monkeypatch):
    binding, port = service
    written: list[bytes] = []
    monkeypatch.setattr(compat_server, "emit_record", written.append)
    tools = [{"type": "function", "name": "shell", "parameters": {}}]
    if binding.client == "anthropic_messages":
        body = _body(binding, system="be brief", tools=[{"name": "shell", "input_schema": {}}])
    else:
        body = _body(binding, instructions="be brief", tools=tools)
    assert _call(port, _path(binding), token=_TOKEN, body=body)[0] == 200
    prefix, ended = (line.decode().rstrip("\n") for line in written)
    record = read_record(prefix)
    assert record["mode"] == "translated" and record["protocol"] == binding.client
    assert record["system"]["chars"] == len("be brief")
    assert record["entries"][0][0] == "shell"
    # What went to the provider is another request: in its own protocol, for the bound model.
    request = read_model_request(ended)
    assert request["mode"] == "translated" and request["protocol"] == "chat_completions"
    assert request["model"] == binding.model and request["outcome"] == "completed"
    assert request["request_bytes"] == len(json.dumps(upstream.requests[-1]["body"]))


def test_the_model_cannot_be_chosen_by_the_caller(service, upstream):
    binding, port = service
    status, text = _call(
        port,
        _path(binding),
        token=_TOKEN,
        body=_body(binding, model="expensive"),
    )
    assert status == 400 and "serves only the model" in text
    assert upstream.requests == []


@pytest.mark.parametrize(
    "data",
    [
        _sse(_chunk("partial"), done=False),
        _sse(_chunk("x", "stop")).replace(b"data: [DONE]", b"data: {not json"),
        _sse(_chunk("x", "stop"), done=False) + b"data: [1, 2]\n\n",
    ],
    ids=["truncated", "malformed-after-finish", "non-object-after-finish"],
)
def test_a_broken_stream_is_a_failure_not_a_success(service, upstream, data, monkeypatch):
    requests = _request_records(monkeypatch)
    binding, port = service
    upstream.respond = lambda handler, body: upstream.stream(handler, data)
    _status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
    if binding.client == "responses":
        assert "response.failed" in text and "response.completed" not in text
    else:
        assert "event: error" in text and "message_stop" not in text
    _wait_until(requests)
    assert [(one["outcome"], one["status_code"]) for one in requests] == [("failed", 200)]


@pytest.mark.parametrize("client", ["responses", "anthropic_messages"])
@pytest.mark.parametrize(
    ("answer", "status"),
    [("refusal", 429), ("broken stream", 200)],
    ids=["refusal", "broken-stream"],
)
def test_a_request_is_recorded_before_the_cli_hears_that_it_failed(
    upstream, monkeypatch, client, answer, status
):
    requests = _request_records(monkeypatch)
    emit = compat_server.emit_record

    def slow(line: bytes) -> bool:
        time.sleep(0.2)
        return emit(line)

    monkeypatch.setattr(compat_server, "emit_record", slow)

    def refused(handler, body):
        handler.send_response(429)
        handler.send_header("content-length", "2")
        handler.end_headers()
        handler.wfile.write(b"{}")

    def broken(handler, body):
        upstream.stream(handler, _sse(_chunk("partial"), done=False))

    upstream.respond = refused if answer == "refusal" else broken
    binding = _binding(client)
    server, port = _serve(binding)
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(
            "POST",
            _path(binding),
            body=json.dumps(_body(binding)),
            headers={"authorization": f"Bearer {_TOKEN}"},
        )
        response = connection.getresponse()
        if answer == "refusal":
            response.read()
        else:
            # As far as the event a CLI takes for the end, not to the end of the connection.
            last = b"response.failed" if client == "responses" else b"event: error"
            text = b""
            while last not in text or not text.endswith(b"\n\n"):
                piece = response.read1(65536)
                assert piece, text
                text += piece
        # The CLI's turn can end here.
        assert [(one["outcome"], one["status_code"]) for one in requests] == [("failed", status)]
    finally:
        connection.close()
        server.shutdown()
        server.server_close()


def _request_records(monkeypatch) -> list[dict[str, Any]]:
    """The records of ended requests, as the service writes them."""
    requests: list[dict[str, Any]] = []

    def emit(line: bytes) -> bool:
        record = read_model_request(line.decode().rstrip("\n"))
        if record is not None:
            requests.append(record)
        return True

    monkeypatch.setattr(compat_server, "emit_record", emit)
    return requests


def _wait_until(filled: list[Any], count: int = 1) -> None:
    """Wait for ``count`` records: the service writes one after it has answered."""
    deadline = time.monotonic() + 10
    while len(filled) < count:
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.mark.parametrize("client", ["responses", "anthropic_messages"])
def test_a_cli_hears_of_everything_a_quiet_provider_sends(upstream, client):
    """It counts the time since the last event: a comment, or a chunk that says nothing, is one."""
    binding = _binding(client)
    server, port = _serve(binding)
    quiet = b": working\n\n" + _sse(_chunk(""), done=False) + b": working\n\n"
    upstream.respond = lambda handler, body: upstream.stream(
        handler, quiet + _sse(_chunk("hi"), _chunk(None, "stop"))
    )
    try:
        _status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
    finally:
        server.shutdown()
        server.server_close()
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {")]
    kinds = [event["type"] for event in events]
    if binding.client == "responses":
        first_text = kinds.index("response.output_text.delta")
        assert kinds[:first_text].count("keepalive") == 2
        assert [event["sequence_number"] for event in events] == list(range(len(events)))
    else:
        assert "keepalive" not in kinds
        # One of them before the answer begins.
        assert kinds[: kinds.index("message_start")] == ["ping"]
        assert kinds[: kinds.index("content_block_delta")].count("ping") == 2
        assert kinds[-1] == "message_stop"


def _clock_of_lines(monkeypatch, seconds: float) -> SimpleNamespace:
    """The service's clock: each line of a provider's answer takes ``seconds``, all else nothing."""
    clock = SimpleNamespace(now=1000.0, time=time.time, sleep=time.sleep)
    clock.monotonic = lambda: clock.now
    received = ModelRequest.received

    def later(request: ModelRequest, data: bytes) -> None:
        clock.now += seconds * bool(data)
        received(request, data)

    monkeypatch.setattr(ModelRequest, "received", later)
    monkeypatch.setattr(compat_server, "time", clock)
    # The first comments are held back for this long, as they are at the real limits.
    monkeypatch.setattr(compat_server, "OPENING_S", 3600.0)
    return clock


@pytest.mark.parametrize("quiet", [b": working\n\n", b"\n", b"event: ping\n\n"])
@pytest.mark.parametrize("client", ["responses", "anthropic_messages"])
def test_a_provider_that_sends_only_signs_of_life_is_given_up(upstream, monkeypatch, client, quiet):
    clock = _clock_of_lines(monkeypatch, 150.0)
    limit = compat_server.MAX_QUIET_TRY_S
    binding = _binding(client)
    server, port = _serve(binding)
    comments = quiet * (8 // quiet.count(b"\n"))

    def slow(handler, _body):
        """Two pauses under the limit with a word between them."""
        word, end = _sse(_chunk("hi"), done=False), _sse(_chunk(None, "stop"))
        upstream.stream(handler, comments + word + comments + end)

    def lost(handler, _body):
        handler.send_response(200)
        handler.end_headers()
        with contextlib.suppress(OSError):
            for _ in range(80):
                handler.wfile.write(quiet)
        handler.close_connection = True

    try:
        upstream.respond = slow
        _status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
        assert "response.completed" in text or "message_stop" in text
        assert clock.now - 1000.0 > limit, "both pauses together are over the limit"
        upstream.respond = lost
        started = clock.now
        _status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
        assert limit < clock.now - started <= limit + 150.0
        assert "response.failed" in text or "event: error" in text
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("client", ["responses", "anthropic_messages"])
def test_the_tries_of_one_request_share_one_limit(upstream, monkeypatch, client):
    """A CLI tries again after each wait, and a lost request would hold the turn for hours."""
    _clock_of_lines(monkeypatch, 5.0)
    monkeypatch.setattr(compat_server, "MAX_QUIET_S", 60.0)
    monkeypatch.setattr(compat_server, "MAX_QUIET_TRY_S", 40.0)
    binding = _binding(client)
    server, port = _serve(binding)

    def lost(handler, _body):
        handler.send_response(200)
        handler.end_headers()
        with contextlib.suppress(OSError):
            for _ in range(40):
                handler.wfile.write(b": working\n\n")
        handler.close_connection = True

    def ask(**changes: Any) -> tuple[int, str]:
        return _call(port, _path(binding), token=_TOKEN, body=_body(binding, **changes))

    def spend(seconds: float) -> None:
        spent = server.patience._spent
        assert len(spent) == 1, "one request waits"
        ((key, (counted, ended)),) = spent.items()
        assert 40.0 < counted <= 45.0, "the silence of the try is counted"
        spent[key] = (seconds, ended)

    try:
        upstream.respond = lost
        status, _text = ask()
        assert status == 200
        # Another request has its own time, and an answer ends the count.
        spend(60.0)
        answer = _sse(_chunk("hi"), _chunk(None, "stop"))
        upstream.respond = lambda handler, _body: upstream.stream(handler, answer)
        key = "input" if client == "responses" else "messages"
        other = [{"role": "user", "content": "another"}]
        status, text = ask(**{key: other})
        assert status == 200 and "hi" in text
        # The CLI streams no answer in its next try, and it is the same request.
        asked = len(upstream.requests)
        for streaming in (False, True):
            status, text = ask(stream=streaming)
            assert status == 400
            assert "The model provider sent no answer for 1 minutes." in text
        assert len(upstream.requests) == asked, "the provider is not asked again"
        # That failed the turn. The owner may send the same again later.
        monkeypatch.setattr(compat_server, "SAME_REQUEST_S", 0.0)
        status, text = ask()
        assert status == 200 and "hi" in text
        assert not server.patience._spent
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("client", ["responses", "anthropic_messages"])
def test_a_try_waits_no_longer_than_its_request_has_left(upstream, monkeypatch, client):
    clock = _clock_of_lines(monkeypatch, 5.0)
    monkeypatch.setattr(compat_server, "MAX_QUIET_S", 60.0)
    monkeypatch.setattr(compat_server, "MAX_QUIET_TRY_S", 40.0)
    binding = _binding(client)
    server, port = _serve(binding)
    upstream.respond = lambda handler, _body: upstream.stream(handler, b": working\n" * 12)

    def waited() -> float:
        started = clock.now
        status, _text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
        assert status == 200
        return clock.now - started

    try:
        # The first is given up at the first line past 40 s, the second at one past the other 15.
        assert [waited(), waited()] == [45.0, 20.0]
    finally:
        server.shutdown()
        server.server_close()


def _wait_for_client_close(handler, seen: list[float]) -> None:
    connection = handler.connection
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        readable, _, _ = select.select([connection], [], [], 0.1)
        if readable and not connection.recv(1, socket.MSG_PEEK):
            seen.append(time.monotonic())
            return


def _cancel_after(port: int, binding: Binding, marker: bytes | None) -> float:
    """Send a request, read up to ``marker`` (or nothing), close; when it closed."""
    client = socket.create_connection(("127.0.0.1", port))
    data = json.dumps(_body(binding)).encode()
    client.sendall(
        f"POST {_path(binding)} HTTP/1.1\r\nhost: x\r\ncontent-type: application/json\r\n"
        f"authorization: Bearer {_TOKEN}\r\ncontent-length: {len(data)}\r\n\r\n".encode()
        + data
    )
    received = b""
    client.settimeout(10)
    while marker is not None and marker not in received:
        chunk = client.recv(65536)
        assert chunk
        received += chunk
    if marker is None:
        time.sleep(0.5)
    closed_at = time.monotonic()
    client.close()
    return closed_at


def _assert_seen_soon(seen: list[float], closed_at: float) -> None:
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        time.sleep(0.05)
    assert seen, "the provider request stayed open after the CLI cancelled"
    assert seen[0] - closed_at < 3.0


def test_a_cancel_before_the_provider_answers_closes_its_request(service, upstream, monkeypatch):
    requests = _request_records(monkeypatch)
    binding, port = service
    seen: list[float] = []
    # A provider still prefilling: no headers yet.
    upstream.respond = lambda handler, body: _wait_for_client_close(handler, seen)
    _assert_seen_soon(seen, _cancel_after(port, binding, None))
    _wait_until(requests)
    assert [(one["outcome"], one["status_code"]) for one in requests] == [("cancelled", None)]


def _chunk_until_closed(handler, data: bytes, seen: list[float]) -> None:
    """Stream ``data`` as one chunk of an answer never ended; wait for the client to close."""
    handler.send_response(200)
    handler.send_header("content-type", "text/event-stream")
    handler.send_header("transfer-encoding", "chunked")
    handler.end_headers()
    handler.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
    handler.wfile.flush()
    _wait_for_client_close(handler, seen)


def _whole(handler: BaseHTTPRequestHandler, body: dict[str, Any]) -> None:
    """A non-streamed answer, with its length: the provider keeps the connection."""
    del body
    data = json.dumps(
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "done"},
                    "finish_reason": "stop",
                }
            ]
        }
    ).encode()
    handler.send_response(200)
    handler.send_header("content-type", "application/json")
    handler.send_header("content-length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


# -- kept upstream connections ---------------------------------------------------


@pytest.fixture
def kept(monkeypatch):
    """However slowly a test runs, no kept connection is too old to use, and no drain too slow."""
    monkeypatch.setattr(compat_server, "MAX_IDLE_S", 3600.0)
    monkeypatch.setattr(compat_server, "DRAIN_TIMEOUT_S", 60.0)


def _kept(handler: BaseHTTPRequestHandler, body: dict[str, Any]) -> None:
    del body
    _Upstream.keep(handler)


def _completed(binding: Binding) -> str:
    return "response.completed" if binding.client == "responses" else "message_stop"


def _answered(port: int, binding: Binding, **changes: Any) -> str:
    """One request, answered 200; the text the CLI got."""
    status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding, **changes))
    assert status == 200, text
    return text


@pytest.mark.parametrize("stream", [True, False], ids=["streamed", "whole"])
def test_requests_one_after_another_share_one_upstream_connection(service, upstream, kept, stream):
    binding, port = service
    upstream.respond = _kept if stream else _whole
    for _ in range(3):
        assert (_completed(binding) if stream else "done") in _answered(
            port, binding, stream=stream
        )
    assert len(upstream.connections) == 1
    assert upstream.ports() == upstream.connections * 3
    # Every request still carries the bound key, and nothing closed the connection.
    assert [request["authorization"] for request in upstream.requests] == [f"Bearer {_KEY}"] * 3
    assert upstream.ended == []
    # A request for a whole answer asks the provider for one.
    assert all(("stream" in request["body"]) is stream for request in upstream.requests)


def test_a_cancelled_request_closes_its_kept_connection_at_once(service, upstream, kept):
    binding, port = service
    upstream.respond = _kept
    _answered(port, binding)
    (first,) = upstream.connections
    seen: list[float] = []
    upstream.respond = lambda handler, body: _chunk_until_closed(
        handler, _sse(_chunk("thinking"), done=False), seen
    )
    _assert_seen_soon(seen, _cancel_after(port, binding, b"thinking"))
    upstream.wait_until(lambda: first in upstream.ended)
    upstream.respond = _kept
    _answered(port, binding)
    # The cancelled request went out on the kept connection, never used again.
    assert upstream.ports()[1] == first
    assert upstream.ports()[2] != first


def test_an_answer_that_ends_with_its_connection_is_not_kept(service, upstream, kept):
    binding, port = service
    upstream.respond = _kept
    _answered(port, binding)
    (first,) = upstream.connections
    # Close-delimited, though the provider holds the connection open after it:
    # the answer ends at ``[DONE]`` all the same.
    upstream.respond = lambda handler, body: upstream.stream(
        handler, _sse(_chunk("hi"), _chunk(None, "stop")), hold_open=8.0
    )
    started = time.monotonic()
    assert _completed(binding) in _answered(port, binding)
    assert time.monotonic() - started < 4.0
    upstream.respond = _kept
    _answered(port, binding)
    assert upstream.ports()[1] == first
    assert upstream.ports()[2] != first


def test_an_error_answer_is_relayed_without_its_body_and_not_kept(
    service, upstream, kept, monkeypatch
):
    requests = _request_records(monkeypatch)
    binding, port = service
    upstream.respond = _kept
    _answered(port, binding)
    (first,) = upstream.connections

    def limited(handler, body):
        data = json.dumps({"error": {"message": f"slow down {_KEY}"}}).encode()
        handler.send_response(429)
        handler.send_header("content-type", "application/json")
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    upstream.respond = limited
    status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
    assert status == 429 and "answered HTTP 429" in text
    assert "slow down" not in text and _KEY not in text
    _wait_until(requests, 2)
    assert [(one["outcome"], one["status_code"]) for one in requests] == [
        ("completed", 200),
        ("failed", 429),
    ]
    # Its body unread, the connection is closed, though the provider kept it.
    upstream.wait_until(lambda: first in upstream.ended)
    upstream.respond = _kept
    _answered(port, binding)
    assert upstream.ports()[1] == first
    assert upstream.ports()[2] != first


def _trickle_after_done(handler, data: bytes, cut_off: list[float]) -> None:
    """Stream ``data`` as one chunk, then one byte every 20 ms until the client closes."""
    handler.send_response(200)
    handler.send_header("content-type", "text/event-stream")
    handler.send_header("transfer-encoding", "chunked")
    handler.end_headers()
    handler.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
    handler.wfile.flush()
    connection = handler.connection
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            readable, _, _ = select.select([connection], [], [], 0.02)
            if readable and not connection.recv(1, socket.MSG_PEEK):
                break
            handler.wfile.write(b"1\r\n:\r\n")
            handler.wfile.flush()
        else:
            handler.wfile.write(b"0\r\n\r\n")
            handler.wfile.flush()
            return
    except OSError:
        pass
    cut_off.append(time.monotonic())


def test_a_stream_still_sending_after_done_is_cut_off_and_not_kept(
    service, upstream, kept, monkeypatch
):
    binding, port = service
    upstream.respond = _kept
    with monkeypatch.context() as patched:
        # The cut-off takes the drains in turn, and would wait for this one's 60 s first.
        patched.setattr(compat_server._UpstreamPool, "bound_drain", lambda _pool, _cancel: None)
        _answered(port, binding)
    monkeypatch.setattr(compat_server, "DRAIN_TIMEOUT_S", 0.1)
    (first,) = upstream.connections
    cut_off: list[float] = []
    # ``[DONE]``, then a byte every 20 ms: every read finds one within the socket's timeout.
    upstream.respond = lambda handler, body: _trickle_after_done(
        handler, _sse(_chunk("hi"), _chunk(None, "stop")), cut_off
    )
    started = time.monotonic()
    assert _completed(binding) in _answered(port, binding)
    answered = time.monotonic() - started
    upstream.wait_until(lambda: first in upstream.ended)
    # The service ended the stream long before the provider would have.
    assert cut_off
    assert answered < 2.0
    upstream.respond = _kept
    _answered(port, binding)
    assert upstream.ports()[1] == first
    assert upstream.ports()[2] != first


def test_a_cut_off_falling_due_after_the_connection_was_kept_changes_nothing(
    service, upstream, kept, monkeypatch
):
    binding, port = service
    cut_offs: list[Callable[[], None]] = []
    monkeypatch.setattr(
        compat_server._UpstreamPool, "bound_drain", lambda _pool, cancel: cut_offs.append(cancel)
    )
    upstream.respond = _kept
    _answered(port, binding)

    def slow(handler, body):
        # The first drain's cut-off falls due while this request waits here.
        del body
        (cut_off,) = cut_offs
        cut_off()
        _Upstream.keep(handler)

    upstream.respond = slow
    assert _completed(binding) in _answered(port, binding)
    upstream.respond = _kept
    _answered(port, binding)
    (first,) = upstream.connections
    assert upstream.ports() == [first] * 3
    assert upstream.ended == []


def test_the_drain_cutoff_leaves_when_idle_and_the_next_drain_starts_it(upstream, monkeypatch):
    monkeypatch.setattr(compat_server, "MAX_IDLE_S", 0.2)
    binding = _binding("responses")
    server, port = _serve(binding)
    try:
        upstream.respond = _kept
        _answered(port, binding)
        pool = server.upstream
        deadline = time.monotonic() + 10
        while pool._cutter is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pool._cutter is None
        cut_off: list[float] = []
        upstream.respond = lambda handler, body: _trickle_after_done(
            handler, _sse(_chunk("hi"), _chunk(None, "stop")), cut_off
        )
        assert _completed(binding) in _answered(port, binding)
        upstream.wait_until(lambda: len(upstream.ended) == 2)
        assert cut_off
    finally:
        server.shutdown()
        server.server_close()


def test_a_connection_the_provider_closed_while_idle_is_not_used(service, upstream, kept):
    binding, port = service
    upstream.respond = _kept
    _answered(port, binding)
    (first,) = upstream.connections

    def answer_then_close(handler, body):
        _Upstream.keep(handler)
        # An answer that keeps the connection, which the provider then lets go.
        handler.close_connection = True

    upstream.respond = answer_then_close
    _answered(port, binding)
    upstream.wait_until(lambda: first in upstream.ended)
    upstream.respond = _kept
    # Not sent on the closed connection, so not a 502.
    _answered(port, binding)
    assert upstream.ports()[1] == first
    assert upstream.ports()[2] != first


def test_a_connection_idle_past_the_bound_is_closed_not_used(service, upstream, kept, monkeypatch):
    binding, port = service
    upstream.respond = _kept
    _answered(port, binding)
    _answered(port, binding)
    (first,) = upstream.connections
    monkeypatch.setattr(compat_server, "MAX_IDLE_S", 0.0)
    _answered(port, binding)
    upstream.wait_until(lambda: first in upstream.ended)
    assert upstream.ports() == [first, first, upstream.connections[1]]


def test_requests_at_once_take_a_connection_each_and_a_few_are_kept(service, upstream, kept):
    binding, port = service
    most = compat_server.MAX_IDLE_CONNECTIONS
    width = 2 * most
    together = threading.Barrier(width, timeout=10)

    def at_once(handler, body):
        # Every request reaches the provider before any is answered.
        together.wait()
        _Upstream.keep(handler)

    upstream.respond = at_once

    def burst() -> list[int]:
        statuses: list[int] = []

        def one() -> None:
            statuses.append(_call(port, _path(binding), token=_TOKEN, body=_body(binding))[0])

        threads = [threading.Thread(target=one) for _ in range(width)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert statuses == [200] * width
        return upstream.ports()[-width:]

    first = burst()
    assert len(set(first)) == width
    upstream.wait_until(lambda: len(upstream.ended) >= width - most)
    closed = set(upstream.ended)
    assert len(closed) == width - most
    second = burst()
    assert len(set(second)) == width
    assert set(second) & set(first) == set(first) - closed
    assert len(upstream.connections) == width + width - most


def test_the_relay_connection_is_kept_too(upstream, kept, monkeypatch):
    binding = Binding.from_launch(
        {
            "AGENT_COMPAT_CLIENT": "responses",
            "AGENT_COMPAT_UPSTREAM_URL": "http://agent-models:8000/api/v1",
            "AGENT_COMPAT_UPSTREAM_RELAY": "1",
            "AGENT_COMPAT_UPSTREAM_KEY": "amd.placeholder",
            "AGENT_COMPAT_MODEL": "m",
            "AGENT_COMPAT_TOKEN": _TOKEN,
        },
        ["cli"],
    )

    def relay(host, port, timeout=None):
        assert (host, port) == ("agent-models", 8000)
        return http.client.HTTPConnection("127.0.0.1", upstream.port, timeout=timeout)

    monkeypatch.setattr(compat_server, "RELAY_CONNECTION", relay)
    upstream.respond = _kept
    server, port = _serve(binding)
    try:
        _answered(port, binding)
        _answered(port, binding)
    finally:
        server.shutdown()
        server.server_close()
    assert len(upstream.connections) == 1
    assert upstream.ports() == upstream.connections * 2


#: What each CLI puts in its own effort field. Claude Code sends ``high`` at
#: Auto too (tests/fixtures/agent_runtime_streams/effort_wire_shapes.md).
_CLIENT_EFFORT = {
    "responses": {"reasoning": {"effort": "high", "summary": "auto"}},
    "anthropic_messages": {"output_config": {"effort": "high"}},
}


@pytest.mark.parametrize("client", ["responses", "anthropic_messages"])
@pytest.mark.parametrize("effort", ["max"])
def test_a_chosen_level_reaches_the_chat_upstream_on_every_request(upstream, client, effort):
    """The original bug: the helper popped the level, so a chosen effort never left it."""
    binding = _binding(client, effort)
    server, port = _serve(binding)
    try:
        for body in (_body(binding, **_CLIENT_EFFORT[client]), _body(binding)):
            assert _call(port, _path(binding), token=_TOKEN, body=body)[0] == 200
    finally:
        server.shutdown()
        server.server_close()
    sent = [request["body"] for request in upstream.requests]
    assert [body.get("reasoning_effort") for body in sent] == [effort, effort]
    for body in sent:
        assert "output_config" not in body and "reasoning" not in body


@pytest.mark.parametrize("client", ["responses", "anthropic_messages"])
def test_at_auto_no_level_reaches_the_upstream_whatever_the_cli_sends(upstream, client):
    binding = _binding(client)
    assert binding.reasoning_effort == ""
    server, port = _serve(binding)
    try:
        body = _body(binding, **_CLIENT_EFFORT[client])
        assert _call(port, _path(binding), token=_TOKEN, body=body)[0] == 200
    finally:
        server.shutdown()
        server.server_close()
    (sent,) = upstream.requests
    assert "reasoning_effort" not in sent["body"]


def test_a_level_is_one_plain_word_from_the_launch_only():
    with pytest.raises(LaunchError, match="reasoning level"):
        _binding("responses", "high; rm -rf /")
    with pytest.raises(LaunchError, match="reasoning level"):
        _binding("responses", "x" * 40)
    env = {
        "AGENT_COMPAT_CLIENT": "responses",
        "AGENT_COMPAT_UPSTREAM_URL": "https://provider.example/v1",
        "AGENT_COMPAT_UPSTREAM_KEY": _KEY,
        "AGENT_COMPAT_MODEL": "m",
        "AGENT_COMPAT_TOKEN": _TOKEN,
        "AGENT_COMPAT_REASONING_EFFORT": "xhigh",
    }
    assert Binding.from_launch(env, ["cli"]).reasoning_effort == "xhigh"
    # Consumed with the other launch variables: the CLI never sees it.
    assert "AGENT_COMPAT_REASONING_EFFORT" not in env


def test_a_launch_without_its_token_key_or_https_upstream_starts_nothing():
    base = {
        "AGENT_COMPAT_CLIENT": "responses",
        "AGENT_COMPAT_UPSTREAM_URL": "https://provider.example/v1",
        "AGENT_COMPAT_UPSTREAM_KEY": _KEY,
        "AGENT_COMPAT_MODEL": "m",
        "AGENT_COMPAT_TOKEN": _TOKEN,
    }
    for missing in (
        "AGENT_COMPAT_TOKEN",
        "AGENT_COMPAT_UPSTREAM_KEY",
        "AGENT_COMPAT_CLIENT",
        "AGENT_COMPAT_MODEL",
    ):
        with pytest.raises(LaunchError):
            Binding.from_launch(
                {k: v for k, v in base.items() if k != missing}, ["cli", "--model", "m"]
            )
    # Not a token the control plane issued.
    with pytest.raises(LaunchError):
        Binding.from_launch({**base, "AGENT_COMPAT_TOKEN": "short"}, ["cli"])
    with pytest.raises(LaunchError):
        Binding.from_launch(
            {**base, "AGENT_COMPAT_UPSTREAM_URL": "http://provider.example/v1"}, ["cli"]
        )
    with pytest.raises(LaunchError, match="argument"):
        Binding.from_launch(dict(base), ["cli", f"--key={TOKEN_PLACEHOLDER}"])
    env = {**base, "AGENT_COMPAT_MODEL": "pinned-model", "OTHER": "kept"}
    binding = Binding.from_launch(env, ["claude"])
    assert binding.model == "pinned-model" and env == {"OTHER": "kept"}
    assert _KEY not in repr(binding) and binding.token not in repr(binding)


#: A CLI stand-in that reports what it was started with. The report appears
#: whole: the test polls for it, and a file opened for writing exists, empty,
#: before its contents are written.
_CLI = """\
import json, os, sys, time
with open(sys.argv[1] + ".partial", "w") as out:
    json.dump({"argv": sys.argv, "env": dict(os.environ), "pid": os.getpid()}, out)
os.replace(sys.argv[1] + ".partial", sys.argv[1])
time.sleep(float(sys.argv[2]))
"""


def _wait_for_report(report: Path, process: subprocess.Popen[bytes]) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while not report.exists() and time.monotonic() < deadline:
        assert process.poll() is None, f"the launcher exited with {process.returncode}"
        time.sleep(0.05)
    return json.loads(report.read_text())


def test_the_launcher_becomes_the_cli_and_its_service_leaves_with_it(tmp_path: Path):
    zipapp = tmp_path / "model-protocol-translator.pyz"
    zipapp.write_bytes(helper_archive())
    cli = tmp_path / "cli.py"
    cli.write_text(_CLI)
    report = tmp_path / "report.json"
    env = {
        "PATH": os.environ["PATH"],
        "AGENT_COMPAT_CLIENT": "anthropic_messages",
        "AGENT_COMPAT_UPSTREAM_URL": "https://provider.example/v1",
        "AGENT_COMPAT_UPSTREAM_KEY": _KEY,
        "AGENT_COMPAT_MODEL": "m",
        "AGENT_COMPAT_TOKEN": _TOKEN,
        "ANTHROPIC_BASE_URL": ORIGIN_PLACEHOLDER,
        "ANTHROPIC_API_KEY": TOKEN_PLACEHOLDER,
        "OPENAI_BASE_URL": f"{ORIGIN_PLACEHOLDER}/v1",
    }
    process = subprocess.Popen(
        [
            "/usr/bin/python3",
            "-I",
            str(zipapp),
            sys.executable,
            str(cli),
            str(report),
            "60",
            ORIGIN_PLACEHOLDER,
        ],
        env=env,
    )
    seen = _wait_for_report(report, process)
    # The process the host spawned is the CLI itself.
    assert seen["pid"] == process.pid
    origin = seen["env"]["ANTHROPIC_BASE_URL"]
    assert origin.startswith("http://127.0.0.1:") and seen["argv"][-1] == origin
    assert seen["env"]["OPENAI_BASE_URL"] == f"{origin}/v1"
    assert seen["env"]["ANTHROPIC_API_KEY"] == _TOKEN
    assert not any(name.startswith("AGENT_COMPAT_") for name in seen["env"])
    assert _KEY not in json.dumps(seen)
    port = int(origin.rsplit(":", 1)[1])
    assert _call(port, "/v1/messages", token=None, body={})[0] == 401
    # Killed, the CLI has no say in it: its parent gone, the service leaves.
    process.kill()
    process.wait(timeout=10)
    _assert_closed(port)


def test_an_unknown_kind_of_entry_is_logged_once(service, upstream, capfd):
    binding, port = service
    items = [{"type": "future_item"}, {"role": "user", "content": "hi"}]
    for _ in range(2):
        _status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding, input=items))
        assert "response.completed" in text
    assert capfd.readouterr().err.count("unknown kind out of the conversation: future_item") == 1


@pytest.mark.parametrize("before", [None, "cut off", CATALOG])
def test_the_cli_gets_the_model_catalog_in_its_own_home(tmp_path: Path, before: str | None):
    zipapp = tmp_path / "model-protocol-translator.pyz"
    zipapp.write_bytes(helper_archive())
    home = tmp_path / "codex"
    catalog = home / "chat-connection-models.json"
    if before is not None:
        home.mkdir()
        catalog.write_text(before)
    setting = f'model_catalog_json="{CATALOG_PLACEHOLDER}"'
    done = subprocess.run(
        ["/usr/bin/python3", "-I", str(zipapp), "/bin/echo", "-c", setting],
        env={
            "PATH": os.environ["PATH"],
            "CODEX_HOME": str(home),
            "AGENT_COMPAT_CLIENT": "responses",
            "AGENT_COMPAT_UPSTREAM_URL": "https://provider.example/v1",
            "AGENT_COMPAT_UPSTREAM_KEY": _KEY,
            "AGENT_COMPAT_MODEL": "gpt-5.5",
            "AGENT_COMPAT_TOKEN": _TOKEN,
        },
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert done.stdout.strip() == f'-c model_catalog_json="{catalog}"'
    assert catalog.read_text() == CATALOG
    assert list(home.iterdir()) == [catalog]


#: The two signals CPython ignores from its start.
_PYTHON_IGNORES = (1 << (signal.SIGPIPE - 1)) | (1 << (signal.SIGXFSZ - 1))
_DISPOSITIONS = ["grep", "-E", "^Sig(Ign|Blk):", "/proc/self/status"]
#: A CLI stand-in that reports what its one child, the service, ignores.
_SERVICE_IGNORES = """\
import os, re
me = os.getpid()
with open(f"/proc/{me}/task/{me}/children") as children:
    (service,) = children.read().split()
with open(f"/proc/{service}/status") as status:
    print(re.search(r"^SigIgn:\\t([0-9a-f]+)$", status.read(), re.M).group(1))
"""


def _run_cli(argv: list[str]) -> str:
    run = subprocess.run(
        argv,
        env={
            "PATH": os.environ["PATH"],
            "AGENT_COMPAT_CLIENT": "responses",
            "AGENT_COMPAT_UPSTREAM_URL": "https://provider.example/v1",
            "AGENT_COMPAT_UPSTREAM_KEY": _KEY,
            "AGENT_COMPAT_MODEL": "m",
            "AGENT_COMPAT_TOKEN": _TOKEN,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    return run.stdout


@pytest.mark.skipif(sys.platform != "linux", reason="reads dispositions from /proc")
def test_the_cli_gets_a_direct_launchs_signals_and_the_service_keeps_pythons(tmp_path: Path):
    """CPython ignores SIGPIPE and SIGXFSZ, and an exec would hand that to the CLI."""
    zipapp = tmp_path / "model-protocol-translator.pyz"
    zipapp.write_bytes(helper_archive())
    helper = ["/usr/bin/python3", "-I", str(zipapp)]

    direct = _run_cli(_DISPOSITIONS)
    behind = _run_cli([*helper, *_DISPOSITIONS])
    service = _run_cli([*helper, sys.executable, "-I", "-c", _SERVICE_IGNORES])

    assert re.findall(r"^Sig(?:Ign|Blk):", behind, re.M) == ["SigBlk:", "SigIgn:"]
    assert behind == direct
    # The service is the launcher's Python, where a closed client stays an error.
    assert int(service, 16) & _PYTHON_IGNORES == _PYTHON_IGNORES


def test_the_wrapper_seam_exists_only_in_test_code(tmp_path: Path):
    # The production launcher module defaults to HTTPS; only test code swaps it.
    assert compat_server.UPSTREAM_CONNECTION is http.client.HTTPSConnection
    assert "UPSTREAM_CONNECTION" in write_wrapper(tmp_path).read_text()


def _assert_closed(port: int) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
        except OSError:
            return
        time.sleep(0.1)
    raise AssertionError("the compatibility service outlived its CLI")


def test_the_answer_after_an_interim_one_is_translated(upstream):
    def respond(handler, _body):
        handler.wfile.write(b"HTTP/1.1 103 Early Hints\r\nlink: </a>\r\n\r\n")
        upstream.stream(handler, _sse(_chunk("hi"), _chunk(None, "stop")))

    upstream.respond = respond
    binding = _binding("anthropic_messages")
    server, port = _serve(binding)
    try:
        for _ in range(2):
            status, text = _call(port, _path(binding), token=_TOKEN, body=_body(binding))
            assert status == 200 and '"hi"' in text
    finally:
        server.shutdown()
        server.server_close()

"""A model request's way to its provider: answered before it was sent whole, or taken slowly."""

from __future__ import annotations

import contextlib
import http.client
import json
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest
from tests.support.tls_wire import Wire, tls_contexts

from cloud_agent_host.loopback import model_passthrough, protocol_translator
from cloud_agent_host.loopback.model_passthrough import PassthroughBinding, _PassthroughServer
from cloud_agent_host.loopback.protocol_translator import Binding, _Server

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_REFUSAL = b'{"error":{"type":"request_too_large"}}'
_TOKEN = "a" * 64
#: Larger than what the kernel takes of a request that nobody reads.
_LARGE = 12_000_000


def _answer(status: str, body: bytes, *headers: str) -> bytes:
    lines = [f"HTTP/1.1 {status}", f"content-length: {len(body)}", *headers]
    return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


class _Provider:
    """A provider on a bare socket: ``scripts`` holds what it does with each connection."""

    def __init__(self, *scripts: Callable[[socket.socket], None], tls: ssl.SSLContext | None):
        self.scripts = scripts
        self.tls = tls
        self.connections = 0
        self.failures: list[Exception] = []
        self._listener = socket.create_server(("127.0.0.1", 0))
        # Little of a request that is not read fits here, whatever the machine's own setting.
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 18)
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        for script in self.scripts:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            self.connections += 1
            # An answer that waits for the client to acknowledge the TLS session tickets is lost
            # when the connection is closed on a request that was not read.
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            try:
                if self.tls is not None:
                    connection = self.tls.wrap_socket(connection, server_side=True)
                script(connection)
            except (OSError, AssertionError) as exc:
                self.failures.append(exc)
            connection.close()
        # A connection more than the test expects is counted, and gets no answer.
        while True:
            try:
                self._listener.accept()[0].close()
            except OSError:
                return
            self.connections += 1

    def close(self) -> None:
        self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()


def _head(connection: socket.socket) -> int:
    """Read a request's head and no more of its body than came along; what of it is left."""
    data = b""
    while b"\r\n\r\n" not in data:
        got = connection.recv(4096)
        assert got, "closed before a request"
        data += got
    head, _, body = data.partition(b"\r\n\r\n")
    lines = (line.partition(b":") for line in head.lower().split(b"\r\n"))
    declared = {name: value.strip() for name, _, value in lines}
    return int(declared[b"content-length"]) - len(body)


def _whole(connection: socket.socket, piece: int = 1 << 20, pause: float = 0.0) -> None:
    """Read a whole request, ``piece`` bytes at a time."""
    left = _head(connection)
    while left > 0:
        got = len(connection.recv(piece))
        assert got, "closed within a request"
        left -= got
        time.sleep(pause)


def _refuse_early(connection: socket.socket) -> None:
    _head(connection)
    connection.sendall(
        _answer("413 Too Large", _REFUSAL, "retry-after: 7", "connection: close"),
    )


def _accept(connection: socket.socket) -> None:
    _whole(connection)
    connection.sendall(_answer("200 OK", b"{}"))


@pytest.fixture(scope="module")
def certificate(tmp_path_factory) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """A provider's TLS context, and the meter's that accepts it."""
    return tls_contexts(tmp_path_factory.mktemp("provider-tls"))


@contextmanager
def _meter(
    *scripts: Callable[[socket.socket], None],
    tls: tuple[ssl.SSLContext, ssl.SSLContext] | None = None,
) -> Iterator[tuple[http.client.HTTPConnection, _Provider]]:
    """A CLI's connection to the meter, in front of a provider that runs ``scripts``."""
    provider = _Provider(*scripts, tls=tls[0] if tls else None)
    binding = PassthroughBinding(host="127.0.0.1", port=provider.port, tls=tls is not None)
    server = _PassthroughServer(socket.create_server(("127.0.0.1", 0)), binding)
    if tls:
        server.tls = tls[1]
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    cli = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
    try:
        yield cli, provider
    finally:
        cli.close()
        server.shutdown()
        server.server_close()
        provider.close()


def _post(
    cli: http.client.HTTPConnection, provider: _Provider, size: int
) -> tuple[http.client.HTTPResponse, bytes]:
    cli.request("POST", f"/127.0.0.1:{provider.port}/v1/messages", b"a" * size)
    response = cli.getresponse()
    return response, response.read()


@pytest.mark.parametrize("encrypted", [False, True], ids=["plain", "tls"])
def test_the_cli_gets_what_a_provider_answered_before_the_whole_request(encrypted, certificate):
    tls = certificate if encrypted else None
    with _meter(_refuse_early, _accept, tls=tls) as (cli, provider):
        response, body = _post(cli, provider, _LARGE)
        assert (response.status, body) == (413, _REFUSAL)
        assert response.getheader("retry-after") == "7"
        assert provider.connections == 1
        # The next request cannot follow one that was sent in part.
        assert _post(cli, provider, 10)[0].status == 200
        assert provider.connections == 2 and provider.failures == []


@pytest.mark.parametrize("encrypted", [False, True], ids=["plain", "tls"])
def test_a_request_answered_early_on_a_kept_connection_is_not_sent_again(encrypted, certificate):
    def twice(connection: socket.socket) -> None:
        _accept(connection)
        _refuse_early(connection)

    with _meter(twice, tls=certificate if encrypted else None) as (cli, provider):
        assert _post(cli, provider, 10)[0].status == 200
        response, body = _post(cli, provider, _LARGE)
        assert (response.status, body) == (413, _REFUSAL)
        assert provider.connections == 1


def test_a_kept_connection_closed_with_a_408_is_replaced():
    """Some servers send one as they close an idle connection; it answers no request."""

    def once(connection: socket.socket) -> None:
        _accept(connection)
        _head(connection)
        connection.sendall(_answer("408 Request Timeout", b"", "connection: close"))

    with _meter(once, _accept) as (cli, provider):
        assert _post(cli, provider, 10)[0].status == 200
        assert _post(cli, provider, _LARGE)[0].status == 200
        assert provider.connections == 2 and provider.failures == []


def test_a_request_may_take_longer_than_the_timeout_while_it_moves(monkeypatch):
    monkeypatch.setattr(model_passthrough, "CONNECT_TIMEOUT_S", 0.7)

    def slowly(connection: socket.socket) -> None:
        _whole(connection, piece=1 << 18, pause=0.05)
        connection.sendall(_answer("200 OK", b"{}"))

    with _meter(slowly) as (cli, provider):
        begun = time.monotonic()
        assert _post(cli, provider, _LARGE)[0].status == 200
        assert time.monotonic() - begun > 2
        assert provider.connections == 1


@pytest.mark.parametrize("kept", [False, True], ids=["new", "kept"])
def test_a_provider_that_stops_reading_is_given_up_and_not_asked_again(kept, monkeypatch):
    monkeypatch.setattr(model_passthrough, "CONNECT_TIMEOUT_S", 0.3)
    given_up = threading.Event()

    def stops(connection: socket.socket) -> None:
        if kept:
            _accept(connection)
        _head(connection)
        given_up.wait(20)

    with _meter(stops, _accept) as (cli, provider):
        if kept:
            assert _post(cli, provider, 10)[0].status == 200
        begun = time.monotonic()
        response, body = _post(cli, provider, _LARGE)
        took = time.monotonic() - begun
        given_up.set()
        assert response.status == 502
        assert json.loads(body)["error"]["message"] == "The model provider could not be reached."
        assert took < 10
        assert provider.connections == 1


@pytest.mark.parametrize("kept", [False, True], ids=["new", "kept"])
def test_a_cli_that_leaves_ends_a_request_still_being_sent(kept):
    ended = threading.Event()
    begun = threading.Event()

    def stops(connection: socket.socket) -> None:
        if kept:
            _accept(connection)
        left = _head(connection)
        begun.set()
        # Nothing more is read until the CLI has left; then what was sent, to its end.
        assert left_early.wait(10)
        while got := len(connection.recv(1 << 20)):
            left -= got
        assert left > 0
        ended.set()

    left_early = threading.Event()
    with _meter(stops, _accept) as (cli, provider):
        if kept:
            assert _post(cli, provider, 10)[0].status == 200
        cli.request("POST", f"/127.0.0.1:{provider.port}/v1/messages", b"a" * _LARGE)
        assert begun.wait(10)
        cli.close()
        time.sleep(0.5)  # the meter looks for the CLI's close every quarter of a second
        left_early.set()
        assert ended.wait(10), provider.failures
        time.sleep(0.2)
        assert provider.connections == 1


@pytest.mark.parametrize("part", ["head", "body"])
def test_a_request_that_the_cli_leaves_is_ended_with_its_tls_layer_in_place(
    part, certificate, monkeypatch
):
    ending = threading.Event()
    end = socket.socket.shutdown

    def slowly(sock: socket.socket, how: int) -> None:
        if isinstance(sock, ssl.SSLSocket):
            ending.set()
            time.sleep(0.5)
        end(sock, how)

    monkeypatch.setattr(socket.socket, "shutdown", slowly)
    sends = threading.Event()

    class Connection(http.client.HTTPSConnection):
        def endheaders(self, *args, **kwargs) -> None:
            sends.set()
            if part == "head":
                assert ending.wait(10)
            super().endheaders(*args, **kwargs)

    monkeypatch.setattr(model_passthrough, "UPSTREAM_CONNECTION", Connection)
    server_tls, client_tls = certificate
    listener = socket.create_server(("127.0.0.1", 0))
    read = 0

    def provide() -> None:
        nonlocal read
        with contextlib.suppress(OSError):
            connection = server_tls.wrap_socket(listener.accept()[0], server_side=True)
            # Nothing is read before the end has begun, so that the send goes on during it.
            assert ending.wait(10)
            while got := connection.recv(1 << 16):
                read += len(got)

    threading.Thread(target=provide, daemon=True).start()
    wire = Wire(listener.getsockname()[1])
    binding = PassthroughBinding(host="127.0.0.1", port=wire.port)
    server = _PassthroughServer(socket.create_server(("127.0.0.1", 0)), binding)
    server.tls = client_tls
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    cli = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
    try:
        cli.request("POST", f"/{binding.authority}/v1/messages", b"a" * _LARGE * 2)
        assert sends.wait(10)
        cli.close()
        assert ending.wait(10)
        assert wire.ended.wait(10)
        wire.check_records()
        assert read > 0, "the send went on while the connection was ended"
    finally:
        server.shutdown()
        server.server_close()
        wire.close()
        listener.close()


@contextmanager
def _translator(
    *scripts: Callable[[socket.socket], None],
) -> Iterator[tuple[Callable[[], int], _Provider]]:
    """A call of a translated CLI's large request, which returns the status it got."""
    provider = _Provider(*scripts, tls=None)
    binding = Binding(
        client="responses",
        host="127.0.0.1",
        port=provider.port,
        path="/v1/chat/completions",
        model="model",
        api_key="fixture-upstream-key-0123456789",
        token=_TOKEN,
        tls=False,
    )
    server = _Server(socket.create_server(("127.0.0.1", 0)), binding)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    body = {"model": "model", "input": "a" * _LARGE, "stream": False}

    def call() -> int:
        cli = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
        headers = {"authorization": f"Bearer {_TOKEN}", "content-type": "application/json"}
        cli.request("POST", "/v1/responses", json.dumps(body), headers)
        try:
            return cli.getresponse().status
        finally:
            cli.close()

    try:
        yield call, provider
    finally:
        server.shutdown()
        server.server_close()
        provider.close()


def _chat_answer(connection: socket.socket) -> None:
    message = {"role": "assistant", "content": "hi"}
    chat = {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}
    connection.sendall(_answer("200 OK", json.dumps(chat).encode()))


def test_a_translated_request_answered_early_keeps_the_provider_s_status():
    def read_whole(connection: socket.socket) -> None:
        _whole(connection)
        _chat_answer(connection)

    with _translator(_refuse_early, read_whole) as (call, provider):
        assert call() == 413
        assert provider.connections == 1
        assert call() == 200
        assert provider.connections == 2 and provider.failures == []


def test_a_translated_request_may_take_longer_than_the_timeout_while_it_moves(monkeypatch):
    monkeypatch.setattr(protocol_translator, "CONNECT_TIMEOUT_S", 0.7)

    def slowly(connection: socket.socket) -> None:
        _whole(connection, piece=1 << 18, pause=0.05)
        _chat_answer(connection)

    with _translator(slowly) as (call, provider):
        begun = time.monotonic()
        assert call() == 200
        assert time.monotonic() - begun > 2
        assert provider.connections == 1

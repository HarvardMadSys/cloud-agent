"""Ending a connection to a model provider leaves its TLS layer in place."""

from __future__ import annotations

import contextlib
import socket
import ssl
import threading
import time

import pytest
from tests.support.tls_wire import Wire, tls_contexts

from cloud_agent_host.loopback.model_passthrough import PassthroughBinding, _PassthroughServer

_ANSWER = b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n{}"


@pytest.fixture
def ending(monkeypatch) -> tuple[threading.Event, threading.Event]:
    """Set once a TLS connection's end has begun; and what that end then waits for."""
    begun, go_on = threading.Event(), threading.Event()
    end = socket.socket.shutdown

    def slowly(sock: socket.socket, how: int) -> None:
        if isinstance(sock, ssl.SSLSocket):
            begun.set()
            go_on.wait(1)
        end(sock, how)

    monkeypatch.setattr(socket.socket, "shutdown", slowly)
    return begun, go_on


def _read_request(connection: ssl.SSLSocket) -> bytes:
    data = b""
    while not data.endswith(b"{}"):
        got = connection.recv(1 << 16)
        if not got:
            break
        data += got
    return data


def test_ending_a_connection_keeps_its_tls_layer(tmp_path, ending):
    begun, go_on = ending
    server_tls, client_tls = tls_contexts(tmp_path)
    listener = socket.create_server(("127.0.0.1", 0))
    received: list[bytes] = []
    arrived = threading.Event()

    def provide() -> None:
        with contextlib.suppress(OSError):
            connection = server_tls.wrap_socket(listener.accept()[0], server_side=True)
            received.append(_read_request(connection))
            arrived.set()
            begun.wait(10)
            connection.sendall(_ANSWER)
            received.append(_read_request(connection))
            go_on.set()

    threading.Thread(target=provide, daemon=True).start()
    wire = Wire(listener.getsockname()[1])
    binding = PassthroughBinding(host="127.0.0.1", port=wire.port)
    meter = _PassthroughServer(socket.create_server(("127.0.0.1", 0)), binding)
    meter.tls = client_tls
    threading.Thread(target=meter.serve_forever, args=(0.01,), daemon=True).start()
    request = (
        f"POST /{binding.authority}/v1/messages HTTP/1.1\r\n"
        "host: loopback\r\ncontent-length: 2\r\n\r\n{}"
    ).encode()
    try:
        with socket.create_connection(("127.0.0.1", meter.server_port)) as cli:
            cli.sendall(request * 2)
            assert arrived.wait(10)
            time.sleep(0.1)  # the meter waits for the answer by now
            cli.shutdown(socket.SHUT_WR)
            assert begun.wait(10)
            assert wire.ended.wait(10)
        wire.check_records()
        assert [data[-2:] for data in received] == [b"{}", b"{}"], "both were sent"
    finally:
        meter.shutdown()
        meter.server_close()
        wire.close()
        listener.close()

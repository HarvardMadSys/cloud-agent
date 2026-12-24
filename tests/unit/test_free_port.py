"""The ``free_port`` fixture: nobody else gets the port, and the server under test can open it."""

from __future__ import annotations

import errno
import socket

import pytest


def test_a_free_port_is_kept_for_the_server_that_will_listen_on_it(free_port) -> None:
    address = ("127.0.0.1", free_port())
    with socket.socket() as other, pytest.raises(OSError) as refused:
        other.bind(address)
    assert refused.value.errno == errno.EADDRINUSE
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(address, timeout=1)
    with socket.create_server(address):
        socket.create_connection(address, timeout=1).close()

"""Ports of the loopback that stay free for the server a test is about to start."""

from __future__ import annotations

import socket
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


@contextmanager
def held_ports() -> Iterator[Callable[[], int]]:
    """Hand out ports that nobody but a server started inside the block gets.

    A port that was only looked up can go to any connection of another test before the server
    opens it. Each of these stays bound until the block ends: Linux then gives it to nobody
    who asks for any port, and lets a server that sets ``SO_REUSEADDR`` listen on it.
    """
    held: list[socket.socket] = []

    def hold() -> int:
        port = socket.socket()
        held.append(port)
        port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        port.bind(("127.0.0.1", 0))
        return int(port.getsockname()[1])

    try:
        yield hold
    finally:
        for port in held:
            port.close()

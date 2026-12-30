"""A process's log as a test serves requests: its own logging setup, over a real uvicorn."""

from __future__ import annotations

import contextlib
import io
import json
import logging
import re
import socket
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

import uvicorn

from cloud_agent import logging_utils
from cloud_agent_shared import log_context
from cloud_agent_shared.logging_utils import UVICORN_LOGGERS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    import pytest

_WAIT_S = 10.0


class _Written(io.StringIO):
    """Standard error of a process that starts now.

    A server that an earlier test left in the middle of a request still prints when that request
    fails. Such a line goes where it would go without this.
    """

    def __init__(self) -> None:
        super().__init__()
        self._before = sys.stderr
        self._earlier = set(threading.enumerate()) - {threading.current_thread()}

    def write(self, text: str) -> int:
        if threading.current_thread() in self._earlier:
            return self._before.write(text)
        return super().write(text)


@contextlib.contextmanager
def process_logs(monkeypatch: pytest.MonkeyPatch) -> Iterator[io.StringIO]:
    """A process that has not set up its logging yet, and what it writes to standard error."""
    written = _Written()
    monkeypatch.setattr(sys, "stderr", written)
    monkeypatch.setattr(logging_utils, "_process_handler", None)
    root = logging.getLogger()
    servers = [logging.getLogger(name) for name in UVICORN_LOGGERS]
    states = [(each, each.handlers[:], each.propagate, each.level) for each in (root, *servers)]
    root.handlers.clear()
    # An earlier test's server can have left these at its own level.
    for each in servers:
        each.handlers.clear()
        each.propagate = True
        each.setLevel(logging.NOTSET)
    try:
        yield written
    finally:
        for each, handlers, propagate, level in states:
            each.handlers[:] = handlers
            each.propagate = propagate
            each.setLevel(level)


@contextlib.contextmanager
def serving(create: Callable[[], Any], **config: Any) -> Iterator[tuple[str, int]]:
    """Serve ``create``'s application on a free local port, and give its address.

    ``config`` can be what a service's own ``main`` gives uvicorn, whose address is not used.
    """
    config |= {"factory": True, "host": "127.0.0.1", "port": 0}
    server = uvicorn.Server(uvicorn.Config(create, **config))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + _WAIT_S
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.01)
    try:
        yield server.servers[0].sockets[0].getsockname()
    finally:
        # It waits for the requests' tasks, which log after their answers.
        server.should_exit = True
        thread.join(_WAIT_S)


def ask(
    create: Callable[[], Any], *paths: str, headers: Mapping[str, str] | None = None, **config: Any
) -> list[int]:
    """Serve ``create``'s application, and send ``paths`` at once on one connection."""
    sent = "".join(f"{name}: {value}\r\n" for name, value in (headers or {}).items())
    with (
        serving(create, **config) as address,
        socket.create_connection(address, timeout=_WAIT_S) as connection,
    ):
        requests = [f"GET {path} HTTP/1.1\r\nHost: api\r\n{sent}" for path in paths]
        requests[-1] += "Connection: close\r\n"
        connection.sendall("".join(f"{request}\r\n" for request in requests).encode())
        answered = b"".join(iter(lambda: connection.recv(65536), b""))
    return [int(status) for status in re.findall(rb"HTTP/1\.1 (\d{3})", answered)]


def ids_of(written: io.StringIO, *messages: str) -> list[dict[str, Any]]:
    """The ids on the one JSON line whose message contains each of ``messages``."""
    lines = [json.loads(line) for line in written.getvalue().splitlines()]
    found = []
    for message in messages:
        [line] = [line for line in lines if message in line["message"]]
        found.append(ids_in(line))
    return found


def ids_in(line: Mapping[str, Any]) -> dict[str, Any]:
    """The ids of one JSON line."""
    return {name: line[name] for name in log_context.LogIds.__annotations__ if name in line}

"""A made-up host name fails at once, as it does on CI (see ``tests/conftest.py``)."""

from __future__ import annotations

import _socket
import asyncio
import socket
import threading
import time
from typing import Any

import pytest

# Far below the seconds a slow resolver takes, far above a refused call.
_AT_ONCE = 1.0

# Every resolver answers these: the loopback addresses, and the name every
# hosts file lists. Whether a resolver answers the fully qualified
# ``LOCALHOST.`` is up to the host: CI's runners do, through systemd-resolved;
# a container with only /etc/hosts and public DNS does not.
_EVERY_RESOLVER_ANSWERS = ("localhost", "127.0.0.1", "::1")


@pytest.mark.parametrize(
    "host",
    [
        "sandbox_manager.test",
        "SANDBOX-MANAGER.TEST.",
        b"sandbox_manager.test",
        "unresolvable.invalid",
        "host.example",
        "control",
        "sandbox-manager-a",
    ],
)
def test_a_name_no_resolver_answers_fails_at_once(host: str | bytes) -> None:
    started = time.monotonic()
    with pytest.raises(socket.gaierror) as raised:
        socket.getaddrinfo(host, 8092)
    assert raised.value.errno == socket.EAI_NONAME
    assert time.monotonic() - started < _AT_ONCE


async def test_an_event_loop_lookup_fails_at_once_too() -> None:
    started = time.monotonic()
    with pytest.raises(socket.gaierror):
        await asyncio.get_running_loop().getaddrinfo("sandbox_manager.test", 8092)
    assert time.monotonic() - started < _AT_ONCE


def _outcome(lookup: Any, *args: Any, **kwargs: Any) -> Any:
    """What ``lookup`` returned, or the error it raised."""
    try:
        return lookup(*args, **kwargs)
    except OSError as error:
        return error


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST.", "127.0.0.1", "::1"])
def test_localhost_and_addresses_are_left_to_the_real_resolver(
    host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The patch wraps socket.getaddrinfo, which asks the system through
    # _socket.getaddrinfo. Listening there shows whether the patch passed the
    # name on. Its result cannot: where the system refuses a name, as a
    # container refuses ``LOCALHOST.``, the patch's own refusal reads the same.
    system_getaddrinfo = _socket.getaddrinfo
    test_thread = threading.get_ident()
    asked: list[tuple[Any, Any]] = []

    def system(name: Any, *args: Any) -> Any:
        answer = _outcome(system_getaddrinfo, name, *args)
        if threading.get_ident() == test_thread:  # not another thread's lookup
            asked.append((name, answer))
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(_socket, "getaddrinfo", system)
    found = _outcome(socket.getaddrinfo, host, 80, type=socket.SOCK_STREAM)

    # The name reached the system as it was given, once, and the caller got
    # the system's own answer, or the very error it raised.
    assert [name for name, _answer in asked] == [host]
    [(_name, answer)] = asked
    if isinstance(answer, OSError):
        assert found is answer
    else:
        assert found == answer
    if host in _EVERY_RESOLVER_ANSWERS and (":" not in host or socket.has_ipv6):
        assert isinstance(found, list) and found

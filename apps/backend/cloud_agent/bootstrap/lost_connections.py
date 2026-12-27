"""Give up a database connection whose other end is gone.

A database machine that loses its power or its network closes nothing, and a proxy in front of one
may keep a connection open that no longer leads anywhere. Without a limit whoever holds such a
connection waits for good, a cancelled caller too: asyncpg waits for the server to confirm it.
"""

from __future__ import annotations

import socket
from typing import Any, override

import asyncpg

#: The kernel asks a silent server whether it is still there after this long, then at each interval.
_IDLE_S = 30
_INTERVAL_S = 10
_UNANSWERED = 3
#: How long the server may take to confirm that it cancelled a statement.
CANCEL_CONFIRMATION_S = 10.0

#: By name: not every platform the tests run on has them all. ``TCP_USER_TIMEOUT`` is left alone: it
#: also ends a healthy connection whose server reads nothing while a statement waits for a lock.
_SOCKET_OPTIONS = {
    "TCP_KEEPIDLE": _IDLE_S,
    "TCP_KEEPINTVL": _INTERVAL_S,
    "TCP_KEEPCNT": _UNANSWERED,
}


class PooledConnection(asyncpg.Connection):
    """A connection that ends when its server is gone, so that the pool opens another."""

    __slots__ = ()

    async def watch(self) -> None:
        """Have the kernel find out when the server's machine is gone."""
        connected = self._transport.get_extra_info("socket")
        if connected.family not in (socket.AF_INET, socket.AF_INET6):
            return
        connected.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in _SOCKET_OPTIONS.items():
            if (option := getattr(socket, name, None)) is not None:
                connected.setsockopt(socket.IPPROTO_TCP, option, value)

    @override
    async def _cancel(self, waiter: Any, cancel_waiter: Any = None) -> None:
        """As asyncpg does, but drop the connection when the server does not confirm in time.

        asyncpg bounds this only by ``command_timeout``, which would end long statements too.
        """
        overdue = self._loop.call_later(CANCEL_CONFIRMATION_S, self.terminate)
        try:
            await super()._cancel(waiter, cancel_waiter)
        finally:
            overdue.cancel()

    @override
    def _cleanup(self) -> None:
        """As asyncpg does when the server closed the connection, and end a write under way."""
        super()._cleanup()
        _end_writes(self._protocol)

    @override
    def _abort(self) -> None:
        """As asyncpg does to drop the connection, and end a write under way."""
        protocol = self._protocol
        super()._abort()
        _end_writes(protocol)


def _end_writes(protocol: Any) -> None:
    """Let a write that waits until the server reads go on; it then meets the connection's error.

    asyncpg does not wake it when the connection ends, so its caller would wait for good.
    """
    if protocol is not None:
        protocol.resume_writing()

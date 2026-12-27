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
#: It closes the connection when nothing it sent was acknowledged for this long.
_UNACKNOWLEDGED_MS = 60_000
#: How long the server may take to confirm that it cancelled a statement.
CANCEL_CONFIRMATION_S = 10.0

#: By name: not every platform the tests run on has them all.
_SOCKET_OPTIONS = {
    "TCP_KEEPIDLE": _IDLE_S,
    "TCP_KEEPINTVL": _INTERVAL_S,
    "TCP_KEEPCNT": _UNANSWERED,
    "TCP_USER_TIMEOUT": _UNACKNOWLEDGED_MS,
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

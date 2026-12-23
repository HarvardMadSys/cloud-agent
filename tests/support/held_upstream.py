"""An upstream whose answers last until the test lets them end, counting its connections.

A streamed model answer, or a clone, holds its connection to the upstream for
as long as it lasts, so the number of such calls a relay serves at once is the
number of connections its client may open. This server sends each answer's
headers at once and its body only when the test lets the calls go, so a test
can hold any number of calls open through a relay's real client. It counts the
connections it accepted, which tells a connection kept for the next call from a
new one.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from types import TracebackType

#: A request whose URL ends with this is answered whole at once, whatever is held.
AT_ONCE = "?at-once"

#: Each call's deadlines. The wait for a pooled connection is cut short, so a
#: pool too small fails the test at once rather than after the relays' fifteen
#: seconds; everything else has time to spare on a busy machine.
_DEADLINES = httpx.Timeout(30.0, pool=1.0)


class HeldUpstream:
    """An HTTP/1.1 server on a loopback port, as an async context manager."""

    def __init__(self) -> None:
        """Serve nothing until entered."""
        self.connections = 0
        self._release = asyncio.Event()
        self._sessions: set[asyncio.StreamWriter] = set()
        self._server: asyncio.Server | None = None

    async def __aenter__(self) -> HeldUpstream:
        """Start listening on a free loopback port."""
        # Room for every call held at once: a connection past the backlog is
        # dropped, and its client tries again only a second later.
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, backlog=1024)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """End every held answer, close every connection and stop listening."""
        self._release.set()
        for writer in list(self._sessions):
            writer.close()
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    @property
    def port(self) -> int:
        """The loopback port this server listens on."""
        assert self._server is not None
        return int(self._server.sockets[0].getsockname()[1])

    async def hold(self, client: httpx.AsyncClient, url: str, calls: int) -> Counter[str]:
        """Have ``calls`` requests in flight at once, each holding its connection, then end them.

        Returns how many ended each way: ``served``, or the name of what was raised.
        """
        self._release = asyncio.Event()

        async def call() -> httpx.Response:
            request = client.build_request("GET", url, timeout=_DEADLINES)
            return await client.send(request, stream=True)

        answers = await asyncio.gather(*(call() for _ in range(calls)), return_exceptions=True)
        self._release.set()
        for answer in answers:
            if isinstance(answer, httpx.Response):
                await answer.aread()
                await answer.aclose()
        return Counter(
            "served" if isinstance(answer, httpx.Response) else type(answer).__name__
            for answer in answers
        )

    async def dialled_while_holding(
        self, client: httpx.AsyncClient, url: str, *, held: int, calls: int
    ) -> int:
        """How many connections ``calls`` requests, one after another, open beside ``held`` others."""
        self._release = asyncio.Event()

        async def hold() -> httpx.Response:
            return await client.send(
                client.build_request("GET", url, timeout=_DEADLINES), stream=True
            )

        answers = await asyncio.gather(*(hold() for _ in range(held)))
        before = self.connections
        for _ in range(calls):
            (await client.get(url + AT_ONCE, timeout=_DEADLINES)).raise_for_status()
        dialled = self.connections - before
        self._release.set()
        for answer in answers:
            await answer.aread()
        return dialled

    async def open_connections(self, *, at_most: int, within: float = 10.0) -> int:
        """How many connections the client still holds open, once its closes have arrived.

        A client closes each connection it does not keep as the answer on it
        ends, and this server notices only when it next reads. Waits up to
        ``within`` for the count to fall to ``at_most``, then a moment longer,
        so that a client keeping fewer shows that too.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + within
        while len(self._sessions) > at_most and loop.time() < deadline:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)
        return len(self._sessions)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._sessions.add(writer)
        try:
            # One request after another, as a connection kept between calls carries them.
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n")
                await writer.drain()
                if AT_ONCE.encode() not in head.split(b"\r\n", 1)[0]:
                    await self._release.wait()
                writer.write(b"ok")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            return
        finally:
            self._sessions.discard(writer)
            writer.close()

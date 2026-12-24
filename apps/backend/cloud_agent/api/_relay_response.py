"""A relay's answers, which give back what their request held however they end.

Starlette stops pulling a body when its caller leaves, a send fails, its task is cancelled or
the upstream raises, and runs a background task only when nothing was raised. So what the
request held is given back in a ``finally``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.responses import Response, StreamingResponse

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Mapping

    from starlette.types import Receive, Scope, Send


class RelayedAnswer(StreamingResponse):
    """An answer streamed back; ``on_end`` runs once it is over, whatever ended it."""

    def __init__(
        self,
        body: AsyncIterator[bytes],
        *,
        status_code: int,
        headers: Mapping[str, str],
        on_end: Callable[[], Awaitable[None]],
    ) -> None:
        """Stream ``body`` with ``status_code`` and ``headers``; ``on_end`` runs once it is over."""
        super().__init__(body, status_code=status_code, headers=headers)
        self._on_end = on_end

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Send the response, then close what it held."""
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.close()

    async def close(self) -> None:
        """Close what an answer that will not be sent held."""
        await self._on_end()


class HeldAnswer(Response):
    """An answer sent whole; ``on_end`` runs once its caller has read it, whatever ended it."""

    def __init__(self, answer: Response, *, on_end: Callable[[], None]) -> None:
        """Send ``answer`` as it is; ``on_end`` runs once it is over."""
        super().__init__(answer.body, status_code=answer.status_code, headers=answer.headers)
        self._on_end = on_end

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Send the response, then give back what it held."""
        start = {"type": "http.response.start", "status": self.status_code}
        try:
            await send({**start, "headers": self.raw_headers})
            await send({"type": "http.response.body", "body": self.body, "more_body": True})
            # The server takes a message once the caller has read what was sent before it.
            await send({"type": "http.response.body", "body": b""})
        finally:
            self._on_end()

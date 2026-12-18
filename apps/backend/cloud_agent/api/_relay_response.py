"""An upstream answer streamed back by a relay, and closed however that ends.

The model and GitHub relays each stream a provider's or GitHub's answer back
while holding what the request was given: its place in the relay's limits, the
upstream connection, and sometimes a client of its own. Starlette stops pulling
a body when its caller leaves, a send fails, its task is cancelled or the
upstream stream raises, and runs a response's background task only when
nothing was raised. So what was held is given back here, in a ``finally``,
rather than in a background task: otherwise an answer broken off mid-body
would keep its place until the garbage collector found it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.responses import StreamingResponse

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
            await self._on_end()


__all__ = ["RelayedAnswer"]

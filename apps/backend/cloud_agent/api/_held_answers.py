"""Answers that give back what their request held, however they end.

Starlette stops pulling a body when its caller leaves, a send fails, its task is cancelled or
the upstream raises, and runs a background task only when nothing was raised. So what the
request held is given back in a ``finally``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi.responses import Response, StreamingResponse

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Mapping

    from starlette.types import Message, Receive, Scope, Send

logger = get_logger(__name__)

#: The most of an answer sent at once when its reader's silence is bounded: a reader is seen to
#: read each time the server takes another piece.
_PIECE_BYTES = 64 * 1024


class _AnswerUnread(Exception):
    """The caller read nothing of its answer for as long as it may."""


def _read_within(send: Send, unread_s: float) -> Send:
    """``send``, ending an answer that its caller has read nothing of for ``unread_s``.

    The server takes a message once enough of those before it has been read. The time that the
    upstream takes to say more is spent outside ``send``, so it never counts.
    """

    async def taken(message: Message) -> None:
        try:
            async with asyncio.timeout(unread_s):
                await send(message)
        except TimeoutError:
            raise _AnswerUnread from None

    async def send_in_pieces(message: Message) -> None:
        body = message.get("body", b"")
        while len(body) > _PIECE_BYTES:
            await taken({**message, "body": body[:_PIECE_BYTES], "more_body": True})
            body = body[_PIECE_BYTES:]
        await taken({**message, "body": body} if "body" in message else message)

    return send_in_pieces


class RelayedAnswer(StreamingResponse):
    """An answer streamed back; ``on_end`` runs once it is over, whatever ended it."""

    def __init__(
        self,
        body: AsyncIterator[bytes],
        *,
        status_code: int,
        headers: Mapping[str, str],
        on_end: Callable[[], Awaitable[None]],
        unread_s: float | None = None,
    ) -> None:
        """Stream ``body`` with ``status_code`` and ``headers``; ``on_end`` runs once it is over.

        With ``unread_s``, an answer its caller reads nothing of for that long is cut.
        """
        super().__init__(body, status_code=status_code, headers=headers)
        self._on_end = on_end
        self._unread_s = unread_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Send the response, then close what it held."""
        if self._unread_s is not None:
            send = _read_within(send, self._unread_s)
        try:
            await super().__call__(scope, receive, send)
        except _AnswerUnread:
            # Left unfinished, so the server closes the connection: at once over TLS, but a plain one
            # only when its caller has read or left.
            logger.info("agent_relay_answer_unread", extra={"event": "agent_relay_answer_unread"})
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

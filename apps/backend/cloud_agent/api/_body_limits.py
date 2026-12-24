"""A request-body ceiling for the surfaces hosts call.

Hosts bypass the public edge and its limits. A route class refuses before FastAPI
parses JSON or authenticates, chunked requests included.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi.routing import APIRoute

from cloud_agent.api.errors import error_response
from cloud_agent_shared.shared_protocol import HOST_REQUEST_BODY_MAX_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from fastapi import Request, Response
    from fastapi.responses import JSONResponse

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


def payload_too_large(limit: int, what: str) -> JSONResponse:
    """The fixed 413 answer, which repeats nothing the caller sent."""
    return error_response(413, "payload_too_large", f"{what} is limited to {limit} bytes.")


async def read_bounded_body(request: Request, limit: int) -> bytes | None:
    """The whole body, or ``None`` once it passes ``limit`` bytes, reading no further."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


class HostBodyLimitRoute(APIRoute):
    """Refuse a request body larger than ``HOST_REQUEST_BODY_MAX_BYTES`` before parsing."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap routes that take a body."""
        handler = super().get_route_handler()
        if not (self.methods or set()) & _BODY_METHODS:
            return handler

        async def bounded_handler(request: Request) -> Response:
            body = await read_bounded_body(request, HOST_REQUEST_BODY_MAX_BYTES)
            if body is None:
                return payload_too_large(HOST_REQUEST_BODY_MAX_BYTES, "A host request body")
            # Request.body() reads this cache; the stream is already consumed.
            request._body = body
            return await handler(request)

        return bounded_handler

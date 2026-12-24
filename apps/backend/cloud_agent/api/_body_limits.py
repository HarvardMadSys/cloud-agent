"""Request-body ceilings for the surfaces hosts call, and for the routes that take large bodies.

Hosts bypass the public edge and its limits. A route class refuses before FastAPI
parses JSON or authenticates, chunked requests included. A route with a large body
confirms its caller first and reads the body only then.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, ClassVar

from fastapi import Depends
from fastapi.dependencies.utils import get_dependant, solve_dependencies
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from cloud_agent.api.errors import error_response
from cloud_agent_shared.shared_protocol import HOST_REQUEST_BODY_MAX_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from fastapi import Request, Response
    from fastapi.responses import JSONResponse

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})

#: What a JSON body of ``AdmittedBodyRoute`` may hold beside the contents of its strings. Their
#: requests need a few hundred bytes.
MAX_STRUCTURE_BYTES = 16 * 1024
#: One JSON string, or the rest of the body after a quote that nothing closes. Possessive, so
#: it never reads a byte twice.
_STRING = re.compile(rb'"(?:[^"\\]++|\\.)*+(?:"|\\?\Z)', re.DOTALL)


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


def mostly_text(body: bytes) -> bool:
    """Whether ``body`` is UTF-8 with at most ``MAX_STRUCTURE_BYTES`` outside its JSON strings.

    Asked before the body is parsed: a list of empty lists takes many times its own size in
    memory, a string about its own.
    """
    if json.detect_encoding(body) not in ("utf-8", "utf-8-sig"):
        return False
    outside, end = 0, 0
    for string in _STRING.finditer(body):
        # With its two quotes, so that many empty strings count as well.
        outside += string.start() - end + 2
        if outside > MAX_STRUCTURE_BYTES:
            return False
        end = string.end()
    return outside + len(body) - end <= MAX_STRUCTURE_BYTES


class AdmittedBodyRoute(APIRoute):
    """Confirm the caller, then read at most ``body_limit`` bytes, then parse them.

    FastAPI reads and parses the body before it runs a dependency. A subclass names its
    route's own check in ``admit``; the route declares it as well, for its value.
    """

    admit: ClassVar[Callable[..., Any]]
    body_limit: ClassVar[int]
    #: The body's name in the refusal of a larger one.
    body_name: ClassVar[str]

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Put the check and the bounds before FastAPI's handler."""
        handler = super().get_route_handler()
        limit, name = self.body_limit, self.body_name

        async def confirmed(_caller: Any = Depends(type(self).admit)) -> None:
            """Its dependency is the check."""

        check = get_dependant(path=self.path_format, call=confirmed)

        async def admitted(request: Request) -> Response:
            solved = await solve_dependencies(
                request=request,
                dependant=check,
                dependency_overrides_provider=request.app,
                async_exit_stack=request.scope["fastapi_inner_astack"],
                embed_body_fields=False,
            )
            if solved.errors:
                raise RequestValidationError(solved.errors)
            body = await read_bounded_body(request, limit)
            if body is None:
                return payload_too_large(limit, name)
            if not mostly_text(body):
                raise RequestValidationError(
                    [{"type": "json_invalid", "loc": ("body",), "msg": "JSON decode error"}]
                )
            # Request.body() reads this cache; the stream is already consumed.
            request._body = body
            return await handler(request)

        return admitted

"""The routes that take a large body: confirm the caller, then read it, a few at a time.

FastAPI reads and parses a body before it runs a dependency, and a parsed body can take many
times its own size in memory. ``AdmittedBodyRoute`` bounds all of it.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import defaultdict
from contextlib import asynccontextmanager, nullcontext
from typing import TYPE_CHECKING, Any, ClassVar

from fastapi import Depends
from fastapi.dependencies.utils import get_dependant, solve_dependencies
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from cloud_agent.api._body_limits import payload_too_large, read_bounded_body
from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api.deps import check_caller_anew
from cloud_agent.api.errors import error_response, typed_error
from cloud_agent.api.services import ApiServices
from cloud_agent.workers.process_services import services_of

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Coroutine

    from fastapi import Request, Response

#: What a JSON body may hold beside the contents of its strings. The requests of these routes
#: need a few hundred bytes.
MAX_STRUCTURE_BYTES = 16 * 1024
#: One JSON string, or the rest of the body after a quote that nothing closes. Possessive, so
#: it never reads a byte twice.
_STRING = re.compile(rb'"(?:[^"\\]++|\\.)*+(?:"|\\?\Z)', re.DOTALL)
#: The bytes that begin no character in UTF-8.
_CONTINUATION = bytes(range(0x80, 0xC0))

#: A larger body, or one that does not say its size, needs one of its route's places in the
#: process.
LARGE_BODY_BYTES = 1024 * 1024
LARGE_BODIES_AT_A_TIME = 2
#: How long a request waits for a place. It holds none of its body meanwhile.
LARGE_BODY_WAIT_S = 5.0
#: How long it may take to send the body. The edge has read all of it before it sends any.
LARGE_BODY_READ_S = 30.0


class LargeBodies:
    """The places for large bodies in this process, by the name of the routes that share them."""

    def __init__(self) -> None:
        self._places: defaultdict[str, asyncio.Semaphore] = defaultdict(
            lambda: asyncio.Semaphore(LARGE_BODIES_AT_A_TIME)
        )

    @asynccontextmanager
    async def place(self, name: str, wait_s: float) -> AsyncIterator[None]:
        """Hold a place, or answer 503 when none is free within ``wait_s``."""
        places = self._places[name]
        try:
            async with asyncio.timeout(wait_s):
                await places.acquire()
        except TimeoutError:
            raise typed_error(
                503,
                "busy",
                "Other large requests are in progress. Try again shortly.",
                **{"Retry-After": str(RETRY_AFTER_SECONDS)},
            ) from None
        try:
            yield
        finally:
            places.release()


def _may_be_large(request: Request) -> bool:
    declared = request.headers.get("content-length", "")
    return not declared.isdecimal() or int(declared) > LARGE_BODY_BYTES


def mostly_text(body: bytes) -> bool:
    """Whether ``body`` is UTF-8 with at most ``MAX_STRUCTURE_BYTES`` outside its JSON strings.

    Asked before the body is parsed: a list of empty lists takes many times its own size in
    memory, a string at most four times.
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


def least_characters(body: bytes) -> int:
    r"""A number of characters that the text in ``body`` reaches or passes, without parsing it.

    Exact without escapes. An escape is two bytes for a character, ``\u`` six, and a pair of
    those twelve.
    """
    characters = len(body.translate(None, _CONTINUATION))
    return characters - body.count(b"\\") - 5 * body.count(b"\\u")


class AdmittedBodyRoute(APIRoute):
    """Confirm the caller, then read at most ``body_limit`` bytes, then parse them.

    A subclass names its route's own check in ``admit``; the route declares it as well, for its
    value. The route's own check reads the session and the account anew, since either may have
    ended, or the browser switched accounts, while the body arrived. A large body holds one of its places until the route has
    answered.
    """

    admit: ClassVar[Callable[..., Any]]
    body_limit: ClassVar[int]
    #: The body's name in the refusal of a larger one.
    body_name: ClassVar[str]
    #: The most characters of text the route takes, when that is fewer than fit ``body_limit``.
    text_limit: ClassVar[int | None] = None
    #: The routes with this name share their places. One whose answer can take long, because it
    #: waits for a host, must not keep those of the others.
    places: ClassVar[str]
    place_wait_s: ClassVar[float] = LARGE_BODY_WAIT_S
    read_s: ClassVar[float] = LARGE_BODY_READ_S

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Put the check and the bounds before FastAPI's handler."""
        handler = super().get_route_handler()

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
            places = services_of(request.app, ApiServices).large_bodies
            async with (
                places.place(self.places, self.place_wait_s)
                if _may_be_large(request)
                else nullcontext(None)
            ):
                refusal = await self._read(request)
                check_caller_anew(request)
                return refusal or await handler(request)

        return admitted

    async def _read(self, request: Request) -> Response | None:
        """Read the body for the handler, or answer the request here."""
        try:
            async with asyncio.timeout(self.read_s):
                body = await read_bounded_body(request, self.body_limit)
        except TimeoutError:
            return error_response(408, "request_timeout", "The request took too long to arrive.")
        if body is None:
            return payload_too_large(self.body_limit, self.body_name)
        if not mostly_text(body):
            raise _refused("json_invalid", "JSON decode error")
        if self.text_limit is not None:
            most = self.text_limit + MAX_STRUCTURE_BYTES
            if least_characters(body) > most:
                message = f"Text should have at most {self.text_limit} characters"
                raise _refused("string_too_long", message)
        # Request.body() reads this cache; the stream is already consumed.
        request._body = body
        return None


def _refused(error_type: str, message: str) -> RequestValidationError:
    return RequestValidationError([{"type": error_type, "loc": ("body",), "msg": message}])

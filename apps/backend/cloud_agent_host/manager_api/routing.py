"""Routes declared on a class, bound to one app."""

from __future__ import annotations

import contextlib
import functools
from typing import TYPE_CHECKING, Any, TypeVar, get_type_hints

from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from cloud_agent_host.refused_call import Refused
from cloud_agent_host.session_lifecycle import CONFLICT_HEADER
from cloud_agent_shared.contract.call import REFUSAL_HEADER, Bytes, Call, Lines, NoFields, Refusal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from fastapi import APIRouter

_Endpoint = TypeVar("_Endpoint", bound="Callable[..., Any]")

#: Where :func:`route` records a method's verb and path.
_ROUTE_ATTRIBUTE = "__sandbox_manager_route__"
#: Where :func:`serves` records the call a method answers.
_CALL_ATTRIBUTE = "__sandbox_manager_call__"


def route(
    method: str, path: str, *, refusals: tuple[Refusal, ...] = ()
) -> Callable[[_Endpoint], _Endpoint]:
    """Declare that the decorated method answers ``method`` requests for ``path``.

    A :class:`Refused` that it raises is named to the caller if it is one of ``refusals``.
    """

    def declare(endpoint: _Endpoint) -> _Endpoint:
        if refusals:

            @functools.wraps(endpoint)
            async def answer(*args: Any, **kwargs: Any) -> Any:
                try:
                    return await endpoint(*args, **kwargs)
                except Refused as exc:
                    if exc.refusal in refusals:
                        exc.headers = {**(exc.headers or {}), REFUSAL_HEADER: exc.refusal.code}
                    raise

            return route(method, path)(answer)  # type: ignore[return-value]
        setattr(endpoint, _ROUTE_ATTRIBUTE, (method, path))
        return endpoint

    return declare


def serves[**Params, Answer: BaseModel](
    call: Call[Any, Answer],
) -> Callable[[Callable[Params, Awaitable[Answer]]], Callable[Params, Awaitable[Response]]]:
    """Declare that the decorated method answers ``call``.

    It takes the request as ``body``, or as ``query`` for a GET, and as ``query`` also what a call
    with a body has there. The answer goes out as the method built it, without the fields it left
    unset: its caller validates it. A :class:`Refused` that it raises is named to the caller if
    ``call`` declares that refusal.
    """

    def declare(
        endpoint: Callable[Params, Awaitable[Answer]],
    ) -> Callable[Params, Awaitable[Response]]:
        @functools.wraps(endpoint)
        async def answer(*args: Params.args, **kwargs: Params.kwargs) -> Response:
            with _naming_refusals(call):
                built = await endpoint(*args, **kwargs)
            # A warning would quote a value of the answer.
            content = built.model_dump_json(exclude_unset=True, warnings=False)
            return Response(content, media_type="application/json")

        setattr(answer, _CALL_ATTRIBUTE, call)
        return route(call.method, call.path)(answer)

    return declare


def streams[**Params](
    call: Call[Any, Lines] | Call[Any, Bytes],
) -> Callable[
    [Callable[Params, Awaitable[StreamingResponse]]],
    Callable[Params, Awaitable[StreamingResponse]],
]:
    """Declare that the decorated method answers ``call`` with a stream.

    A :class:`Refused` is named as :func:`serves` does. Once the stream has begun, only a line of it
    can say that something failed, and a file is cut short.
    """

    def declare(
        endpoint: Callable[Params, Awaitable[StreamingResponse]],
    ) -> Callable[Params, Awaitable[StreamingResponse]]:
        @functools.wraps(endpoint)
        async def answer(*args: Params.args, **kwargs: Params.kwargs) -> StreamingResponse:
            with _naming_refusals(call):
                return await endpoint(*args, **kwargs)

        setattr(answer, _CALL_ATTRIBUTE, call)
        return route(call.method, call.path)(answer)

    return declare


@contextlib.contextmanager
def _naming_refusals(call: Call[Any, Any]) -> Iterator[None]:
    """Name a :class:`Refused` to the caller if ``call`` declares that refusal."""
    try:
        yield
    except Refused as exc:
        exc.headers = _headers_naming(exc, call)
        raise


def _headers_naming(exc: Refused, call: Call[Any, Any]) -> dict[str, str]:
    """The headers of ``exc`` as the answer to ``call``.

    They name the refusal if ``call`` declares it, in place of :data:`CONFLICT_HEADER`, which no
    control plane has read. A runner of a build that reads only that one never sees the change:
    ``deploy/host/sandbox_host.sh`` stops the runner and every turn before it replaces the manager.
    If the manager were replaced alone, a turn already running would no longer learn that the new
    one does not know its activation. Its point before the run would count as failed, and a refused
    ``forget-installation`` would fail the turn, where both now give it back to the queue. An
    acquire that meets a momentary conflict would go back to the queue at once, where it is now
    asked again.
    """
    headers = dict(exc.headers or {})
    if exc.refusal in call.refusals:
        headers.pop(CONFLICT_HEADER, None)
        headers[REFUSAL_HEADER] = exc.refusal.code
    return headers


def served_call(endpoint: object) -> Call[Any, Any] | None:
    """The call ``endpoint`` was declared to answer, if any."""
    call: Call[Any, Any] | None = getattr(endpoint, _CALL_ATTRIBUTE, None)
    return call


def _require_types(call: Call[Any, Any], endpoint: Callable[..., Any]) -> None:
    """Refuse a method that takes or answers another type than its ``call`` says."""
    hints = get_type_hints(endpoint)
    taken = (hints.get("body", NoFields), hints.get("query", NoFields))
    asked = (NoFields, call.request) if call.method == "GET" else (call.request, call.in_query)
    answered = StreamingResponse if call.answer in (Lines, Bytes) else call.answer
    if taken != asked or hints.get("return") is not answered:
        raise TypeError(
            f"{getattr(endpoint, '__qualname__', endpoint)} takes or answers another type than "
            f"{call.method} {call.path} declares"
        )


def bind(router: APIRouter, routes: object) -> None:
    """Add every route ``routes`` declares to ``router``, in the order its class declares them.

    ``router`` is the app's own: an included ``APIRouter`` becomes a lazy wrapper on this
    FastAPI. The app's own dependencies, its token check first, run before the route's.
    """
    for name, member in vars(type(routes)).items():
        declared = getattr(member, _ROUTE_ATTRIBUTE, None)
        if declared is not None:
            method, path = declared
            if (call := served_call(member)) is not None:
                _require_types(call, member)
            router.add_api_route(path, getattr(routes, name), methods=[method])

"""Routes declared on a class, bound to one app."""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any, TypeVar, get_type_hints

from fastapi import HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from cloud_agent_shared.contract.call import NoFields

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import APIRouter

    from cloud_agent_shared.contract.call import Call, Refusal

_Endpoint = TypeVar("_Endpoint", bound="Callable[..., Any]")

#: Where :func:`route` records a method's verb and path.
_ROUTE_ATTRIBUTE = "__sandbox_manager_route__"
#: Where :func:`serves` records the call a method answers.
_CALL_ATTRIBUTE = "__sandbox_manager_call__"


def route(method: str, path: str) -> Callable[[_Endpoint], _Endpoint]:
    """Declare that the decorated method answers ``method`` requests for ``path``."""

    def declare(endpoint: _Endpoint) -> _Endpoint:
        setattr(endpoint, _ROUTE_ATTRIBUTE, (method, path))
        return endpoint

    return declare


def serves[**Params, Answer: BaseModel](
    call: Call[Any, Answer],
) -> Callable[[Callable[Params, Awaitable[Answer]]], Callable[Params, Awaitable[Response]]]:
    """Declare that the decorated method answers ``call``, whose request it takes as ``body``.

    The answer goes out as the method built it, without the fields it left unset: its caller
    validates it.
    """

    def declare(
        endpoint: Callable[Params, Awaitable[Answer]],
    ) -> Callable[Params, Awaitable[Response]]:
        @functools.wraps(endpoint)
        async def answer(*args: Params.args, **kwargs: Params.kwargs) -> Response:
            built = await endpoint(*args, **kwargs)
            # A warning would quote a value of the answer.
            content = built.model_dump_json(exclude_unset=True, warnings=False)
            return Response(content, media_type="application/json")

        setattr(answer, _CALL_ATTRIBUTE, call)
        return route(call.method, call.path)(answer)

    return declare


def served_call(endpoint: object) -> Call[Any, Any] | None:
    """The call ``endpoint`` was declared to answer with :func:`serves`, if any."""
    call: Call[Any, Any] | None = getattr(endpoint, _CALL_ATTRIBUTE, None)
    return call


def refused(refusal: Refusal, detail: str) -> HTTPException:
    """The answer that carries ``refusal``, with a sentence that says why."""
    return HTTPException(status_code=refusal.status, detail=detail)


def _require_types(call: Call[Any, Any], endpoint: Callable[..., Any]) -> None:
    """Refuse a method that takes or answers another type than its ``call`` says."""
    hints = get_type_hints(endpoint)
    if hints.get("body", NoFields) is not call.request or hints.get("return") is not call.answer:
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

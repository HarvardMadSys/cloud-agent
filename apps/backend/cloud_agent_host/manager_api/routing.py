"""Routes declared on a class, bound to one app."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import APIRouter

_Endpoint = TypeVar("_Endpoint", bound="Callable[..., Any]")

#: Where :func:`route` records a method's verb and path.
_ROUTE_ATTRIBUTE = "__sandbox_manager_route__"


def route(method: str, path: str) -> Callable[[_Endpoint], _Endpoint]:
    """Declare that the decorated method answers ``method`` requests for ``path``."""

    def declare(endpoint: _Endpoint) -> _Endpoint:
        setattr(endpoint, _ROUTE_ATTRIBUTE, (method, path))
        return endpoint

    return declare


def bind(router: APIRouter, routes: object) -> None:
    """Add every route ``routes`` declares to ``router``, in the order its class declares them.

    ``router`` is the app's own: an included ``APIRouter`` becomes a lazy wrapper on this
    FastAPI. The app's own dependencies, its token check first, run before the route's.
    """
    for name, member in vars(type(routes)).items():
        declared = getattr(member, _ROUTE_ATTRIBUTE, None)
        if declared is not None:
            method, path = declared
            router.add_api_route(path, getattr(routes, name), methods=[method])

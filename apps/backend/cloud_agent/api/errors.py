"""Public error categories, and the one mapping of domain refusals onto HTTP."""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING, Any, cast

from fastapi import HTTPException
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from pydantic_core import to_jsonable_python
from starlette.exceptions import HTTPException as StarletteHTTPException

from cloud_agent.domain.conversation_refusals import ConversationNotFound
from cloud_agent.domain.errors import Refused, Unavailable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import FastAPI, Request, Response


class AgentConfigurationError(HTTPException):
    """The deployment cannot verify access until its configuration is corrected."""

    def __init__(self) -> None:
        """Name a stable category without exposing configuration or credentials."""
        super().__init__(
            status_code=503,
            detail=error_detail(
                "agent_configuration_error",
                "Agent sign-in is not configured correctly. Contact the service administrator.",
            ),
        )


def error_detail(error_type: str, message: str, **fields: Any) -> dict[str, Any]:
    """The ``{"error": {"type", "message"}}`` envelope of every typed refusal."""
    return {"error": {"type": error_type, **fields, "message": message}}


def typed_error(status_code: int, error_type: str, message: str, **headers: str) -> HTTPException:
    """An ``HTTPException`` in the typed envelope."""
    return HTTPException(status_code, error_detail(error_type, message), headers or None)


def error_response(status_code: int, error_type: str, message: str, **headers: str) -> JSONResponse:
    """An uncacheable response in the typed envelope, for code outside a route handler."""
    return JSONResponse(
        status_code=status_code,
        content={"detail": error_detail(error_type, message)},
        headers={"Cache-Control": "no-store", **headers},
    )


def no_such_thread_error(thread_id: str) -> HTTPException:
    """A conversation this owner does not have, answered like a missing one."""
    return as_http_exception(ConversationNotFound(thread_id))


_STATUS_BY_KIND = {
    "invalid": 400,
    "forbidden": 403,
    "not_found": 404,
    "timed_out": 408,
    "conflict": 409,
    "too_large": 413,
    "limited": 429,
    "unprocessable": 422,
}

#: The refusals and outages answered with another status than their kind's.
_STATUS_BY_TYPE = {
    # The request had the right form, and what it says cannot be used.
    "invalid_project": 422,
    "memory_invalid": 422,
    "settings_refused": 422,
    "ssh_server_unavailable": 422,
    # A host or a model provider answered, and not with what was asked for.
    "invalid_native_fork_receipt": 502,
    "invalid_rewrite": 502,
    "rewrite_provider_failed": 502,
    # A model provider did not answer in time.
    "model_connection_verification_timeout": 504,
}

#: Said to be uncacheable on every route, not only on those that say so of all their answers.
_UNCACHED_TYPES = frozenset({"repo_access_unavailable"})


def as_http_exception(exc: Refused | Unavailable) -> HTTPException:
    """The ``HTTPException`` the API answers a domain refusal or outage with."""
    default = _STATUS_BY_KIND[exc.kind] if isinstance(exc, Refused) else 503
    status = _STATUS_BY_TYPE.get(exc.type or "", default)
    detail: Any
    if exc.type is None:
        detail = exc.message
    else:
        details = exc.details if isinstance(exc, Refused) else {}
        detail = error_detail(exc.type, exc.message, **to_jsonable_python(details))
    headers = {}
    if exc.type in _UNCACHED_TYPES:
        headers["Cache-Control"] = "no-store"
    if exc.retry_after_seconds is not None:
        headers["Retry-After"] = str(exc.retry_after_seconds)
    return HTTPException(status_code=status, detail=detail, headers=headers or None)


async def raising_http(
    handler: Callable[[Request], Awaitable[Response]], request: Request
) -> Response:
    """Run a route handler, raising a domain error as the ``HTTPException`` it maps to."""
    try:
        return await handler(request)
    except (Refused, Unavailable) as exc:
        raise as_http_exception(exc) from exc


def install_domain_errors(app: FastAPI) -> None:
    """Answer a domain error through the app's own ``HTTPException`` handler."""

    async def answer(request: Request, exc: Exception) -> Response:
        handler = app.exception_handlers.get(StarletteHTTPException, http_exception_handler)
        response = handler(request, as_http_exception(cast("Refused | Unavailable", exc)))
        return await response if inspect.isawaitable(response) else response

    app.add_exception_handler(Refused, answer)
    app.add_exception_handler(Unavailable, answer)

"""An owner's slow request, answered as an event stream: what it has reached, then its answer.

Only a client that accepts ``text/event-stream`` gets one. The progress goes down the request
that does the work, so nothing is stored for it and any replica can serve it. The stream's own
status is sent before the work ends, so its last frame, ``answer``, holds the status and body
the plain request would have been answered with. Work that ends without reporting any progress
is answered plainly.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
from typing import TYPE_CHECKING, Any, TypeVar

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from cloud_agent.api._database_unavailable import (
    database_unavailable,
    database_unavailable_response,
)
from cloud_agent.api._live_stream import SSE_HEADERS
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.api.errors import as_http_exception
from cloud_agent.application.detached_work import start_detached
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from fastapi import Request, Response
    from pydantic import BaseModel

#: The catch-all's logger, where the deployment's log selection reads request failures.
logger = get_logger("cloud_agent.app")

_Answer = TypeVar("_Answer", bound="BaseModel")

#: A comment frame after this long without one. The web client gives up a stream that delivers
#: nothing for 45 s (``STREAM_IDLE_TIMEOUT_MS``), so keep this well under that.
_KEEPALIVE_S = 15.0


def accepts_event_stream(request: Request) -> bool:
    """Select SSE only when the caller explicitly accepts it with positive quality."""
    for offered in request.headers.get("accept", "").lower().split(","):
        media_type, *parameters = offered.strip().split(";")
        if media_type != "text/event-stream":
            continue
        quality = "1"
        for parameter in parameters:
            key, _, value = parameter.strip().partition("=")
            if key == "q":
                quality = value
        try:
            if float(quality) > 0:
                return True
        except ValueError:
            continue
    return False


async def answer_with_progress(
    request: Request,
    work: Callable[[Callable[[dict[str, Any]], None] | None], Awaitable[_Answer]],
    *,
    status_code: int = 200,
) -> _Answer | Response:
    """Run ``work``, streaming what it reports when the client accepts a stream.

    ``work`` is given the function to report with, or ``None``. ``status_code`` is that of its
    answer. A client that leaves does not stop the work, as it does not stop a plain request.
    """
    if not accepts_event_stream(request):
        return await work(None)
    updates: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def run() -> _Answer:
        return await work(updates.put_nowait)

    task = start_detached(run())
    task.add_done_callback(lambda _: updates.put_nowait(None))
    first = await updates.get()
    if first is None:
        return await task

    async def frames() -> AsyncIterator[str]:
        update: dict[str, Any] | None = first
        try:
            while update is not None:
                yield _frame("progress", update)
                while True:
                    try:
                        update = await asyncio.wait_for(updates.get(), _KEEPALIVE_S)
                        break
                    except TimeoutError:
                        yield ": keepalive\n\n"
            yield _frame("answer", await _settled(request, task, status_code))
        finally:
            if not task.done():
                task.add_done_callback(functools.partial(_note_unread, request))

    return StreamingResponse(frames(), media_type="text/event-stream", headers=SSE_HEADERS)


def _frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def _settled(request: Request, task: asyncio.Task[Any], status_code: int) -> dict[str, Any]:
    """The status and body the finished ``task`` answers with."""
    try:
        answer = await task
    except Exception as exc:
        return await _refusal(request, exc)
    return {"status": status_code, "body": answer.model_dump(mode="json")}


async def _refusal(request: Request, exc: Exception) -> dict[str, Any]:
    """What the route and the app would answer ``exc`` with, had the stream not begun."""
    if isinstance(exc, Refused | Unavailable):
        exc = as_http_exception(exc)
    if isinstance(exc, HTTPException):
        return {"status": exc.status_code, "body": {"detail": exc.detail}}
    response = _route_response(request, exc)
    if response is None and (handler := _app_handler(request, exc)) is not None:
        answered = handler(request, exc)
        response = await answered if inspect.isawaitable(answered) else answered
    if response is None:
        _log_failure(exc, request.url.path)
        if database_unavailable(exc):
            response = database_unavailable_response(request.scope)
    if response is not None:
        return {"status": response.status_code, "body": json.loads(bytes(response.body))}
    return {"status": 500, "body": {"detail": "Internal Server Error"}}


def _route_response(request: Request, exc: Exception) -> Response | None:
    """The answer of the route's own policy to ``exc``, if it has one."""
    route = request.scope.get("route")
    return route.domain_response(exc) if isinstance(route, SensitiveRoute) else None


def _app_handler(request: Request, exc: Exception) -> Callable[..., Any] | None:
    """The handler the app has for the type of ``exc``, other than its catch-all."""
    app = request.scope.get("app")
    handlers = {} if app is None else app.exception_handlers
    kinds = (kind for kind in type(exc).__mro__ if kind is not Exception)
    return next((handlers[kind] for kind in kinds if kind in handlers), None)


def _log_failure(exc: Exception, path: str) -> None:
    """Log what is no refusal as the app logs it for a plain request."""
    if database_unavailable(exc):
        event = "agent_database_unavailable"
        logger.warning(event, exc_info=exc, extra={"event": event, "path": path})
    else:
        event = "unhandled_request_error"
        logger.error(event, exc_info=exc, extra={"event": event, "path": path})


def _note_unread(request: Request, task: asyncio.Task[Any]) -> None:
    """Log the failure of work whose client has left; a refusal has no reader."""
    exc = None if task.cancelled() else task.exception()
    if not isinstance(exc, Exception) or isinstance(exc, Refused | Unavailable | HTTPException):
        return
    if _route_response(request, exc) is None and _app_handler(request, exc) is None:
        _log_failure(exc, request.url.path)

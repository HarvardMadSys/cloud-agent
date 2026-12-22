"""Time HTTP requests by route template, method and status class."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from prometheus_client import Counter, Histogram
from starlette.requests import ClientDisconnect

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: The route of a request no route matched, whatever its path was.
UNMATCHED = "unmatched"

#: The status class of a request whose client went away before it was answered,
#: as in the middle of an upload or of an MCP call's approval wait. No response
#: was sent, so it is no error of the API's (5xx) and no refusal (4xx).
CLIENT_DISCONNECT = "client_disconnect"

#: A caller may send any word as a method; the others share the label ``other``.
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

HTTP_REQUESTS = Counter(
    "cloud_agent_http_requests_total",
    "Requests, by the status class of their response.",
    ("route", "method", "status_class"),
    registry=None,
)
HTTP_DURATION = Histogram(
    "cloud_agent_http_request_duration_seconds",
    "Time from a request's arrival to the start of its response.",
    ("route", "method"),
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    registry=None,
)


def _template(scope: Scope) -> str:
    """The full path template of the route that matched ``scope``.

    Routing writes the route into the scope. FastAPI keeps an included router
    as it was defined, so that route's own path lacks the prefixes of the
    routers that include it; the context FastAPI writes beside it has them.
    That context is not public API: a test compares every route's label with
    its template, and without the context the label is the route's own path.
    """
    route = scope.get("route")
    context = scope.get("fastapi", {}).get("effective_route_context")
    if context is not None and getattr(context, "original_route", None) is route:
        route = context
    return getattr(route, "path", None) or UNMATCHED


class HttpMetrics:
    """Record each request when its response starts, and pass every message on as it is.

    The time ends where the response starts, so a stream that stays open for
    minutes does not read as a slow request. Plain ASGI: nothing is buffered.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, and record it once."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        arrived = time.perf_counter()
        recorded = left = False

        def record(status_class: str) -> None:
            nonlocal recorded
            recorded = True
            route = _template(scope)
            method = scope["method"] if scope["method"] in _METHODS else "other"
            HTTP_REQUESTS.labels(route, method, status_class).inc()
            if status_class != CLIENT_DISCONNECT:
                HTTP_DURATION.labels(route, method).observe(time.perf_counter() - arrived)

        async def heard() -> Message:
            nonlocal left
            message = await receive()
            if message["type"] == "http.disconnect":
                left = True
            return message

        async def watched(message: Message) -> None:
            if message["type"] == "http.response.start" and not recorded:
                record(f"{message['status'] // 100}xx")
            await send(message)

        try:
            await self.app(scope, heard, watched)
        except ClientDisconnect:
            if not recorded:
                record(CLIENT_DISCONNECT)
            raise
        except asyncio.CancelledError:
            # The MCP relay ends a call this way once it hears that its caller
            # left. A request cancelled for another reason, as when the server
            # stops, was not the client's doing and is not counted.
            if left and not recorded:
                record(CLIENT_DISCONNECT)
            raise
        except Exception:
            # Starlette's catch-all, outside every middleware, answers it 500.
            if not recorded:
                record("5xx")
            raise


__all__ = ["CLIENT_DISCONNECT", "HTTP_DURATION", "HTTP_REQUESTS", "UNMATCHED", "HttpMetrics"]

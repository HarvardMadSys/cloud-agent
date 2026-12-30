"""Composable response policy for routes that receive sensitive input."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from fastapi import (
    HTTPException,
    Response,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from cloud_agent.api.errors import raising_http
from cloud_agent_shared.storable_text import encodable_json

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Mapping, Sequence

    from fastapi import Request

#: Bounds, so that an answer never grows with the body it refused.
MAX_LISTED_ERRORS = 100
MAX_LOCATION_STEPS = 16
MAX_LOCATION_STEP_CHARS = 200
MAX_MESSAGE_CHARS = 500
#: What ends a step, a location or a message cut short.
CUT = "\u2026"


def _whole_or_cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + CUT


def _location(loc: Sequence[str | int]) -> list[str | int]:
    steps: list[str | int] = [
        _whole_or_cut(step, MAX_LOCATION_STEP_CHARS) if isinstance(step, str) else step
        for step in loc[:MAX_LOCATION_STEPS]
    ]
    if len(loc) > MAX_LOCATION_STEPS:
        steps.append(CUT)
    return steps


def input_free_errors(
    errors: Sequence[Mapping[str, Any]],
    message: Callable[[Mapping[str, Any]], str] | None = None,
) -> list[dict[str, Any]]:
    """Where each validation error is and why, never the input it refused.

    Bounded in number and length. ``message`` words an error's ``msg`` for a route
    that words its own.
    """
    listed: list[dict[str, Any]] = [
        {
            "loc": _location(error["loc"]),
            "msg": _whole_or_cut(
                str(error["msg"] if message is None else message(error)), MAX_MESSAGE_CHARS
            ),
            "type": error["type"],
        }
        for error in errors[:MAX_LISTED_ERRORS]
    ]
    if len(errors) > MAX_LISTED_ERRORS:
        listed.append(
            {
                "loc": [],
                "msg": f"Only the first {MAX_LISTED_ERRORS} of {len(errors)} errors are listed.",
                "type": "too_many_errors",
            }
        )
    return listed


def validation_answer(errors: Sequence[Mapping[str, Any]]) -> JSONResponse:
    """The 422 for a request that failed validation: :func:`input_free_errors`."""
    return encodable_422({"detail": input_free_errors(errors)})


def no_store(response: Response) -> Response:
    """Mark a response as non-cacheable, keeping an event stream's ``no-transform``."""
    kept = "no-transform" in response.headers.get("Cache-Control", "")
    response.headers["Cache-Control"] = "no-store, no-transform" if kept else "no-store"
    return response


async def never_cached(response: Response) -> None:
    """Router dependency: keep every answer out of caches. Async, so it takes no pool thread.

    FastAPI drops what a dependency set on ``response`` for a route that returns a response of
    its own, so such a route states its policy itself, with :func:`no_store` for instance.
    """
    no_store(response)


def no_store_exception(exc: HTTPException) -> HTTPException:
    """Add ``no-store`` without discarding challenges or other HTTP headers."""
    exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
    return exc


def encodable_422(content: Any) -> JSONResponse:
    """A 422 with half of any surrogate pair replaced (U+FFFD).

    An error can name the body's own keys, and Starlette's UTF-8 cannot encode half
    a pair: the 422 would be answered as a 500.
    """
    return JSONResponse(status_code=422, content=encodable_json(content))


class SensitiveRoute(APIRoute):
    """Sanitize validation failures and apply ``no-store`` to every answer."""

    validation_exceptions: ClassVar[tuple[type[Exception], ...]] = (RequestValidationError,)

    def validation_response(self, exc: Exception) -> Response:
        """The input-free 422."""
        assert isinstance(exc, RequestValidationError)
        return validation_answer(exc.errors())

    def domain_response(self, exc: Exception) -> Response | None:
        """Translate a known domain exception, or decline with ``None``."""
        return None

    def http_exception_response(self, exc: HTTPException) -> Response | None:
        """Optionally render an HTTP exception locally instead of re-raising it."""
        return None

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap FastAPI's handler."""
        handler = super().get_route_handler()

        async def sensitive(request: Request) -> Response:
            try:
                response = await raising_http(handler, request)
            except self.validation_exceptions as exc:
                response = self.validation_response(exc)
            except HTTPException as exc:
                translated = self.http_exception_response(exc)
                if translated is None:
                    no_store_exception(exc)
                    raise
                response = translated
            except Exception as exc:
                translated = self.domain_response(exc)
                if translated is None:
                    raise
                response = translated
            return no_store(response)

        return sensitive

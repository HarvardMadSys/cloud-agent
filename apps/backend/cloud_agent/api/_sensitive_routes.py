"""Composable response policy for routes that receive sensitive input."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from cloud_agent.api.errors import raising_http
from cloud_agent_shared.storable_text import encodable_json

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from fastapi import Request, Response


def no_store(response: Response) -> Response:
    """Mark a successful or locally translated response as non-cacheable."""
    response.headers["Cache-Control"] = "no-store"
    return response


def no_store_exception(exc: HTTPException) -> HTTPException:
    """Add ``no-store`` without discarding challenges or other HTTP headers."""
    exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
    return exc


def encodable_json_response(content: Any, *, status_code: int) -> JSONResponse:
    """A JSON response with half of any surrogate pair in it replaced (U+FFFD).

    For a validation answer, which repeats what the body sent: where each
    error is names the body's own keys, and FastAPI's default answer also
    repeats each refused value. JSON can carry half a surrogate pair, but
    Starlette writes UTF-8, which cannot encode one: the answer would fail as
    it was written, and the 422 would be answered as a 500.
    """
    return JSONResponse(status_code=status_code, content=encodable_json(content))


class SensitiveRoute(APIRoute):
    """Sanitize validation failures and apply ``no-store`` to every answer.

    Feature subclasses keep their wire-specific validation text and domain
    mappings in small hooks. This class owns the security-sensitive mechanics:
    every generated handler is wrapped, HTTP exception headers survive, and
    both successful and translated responses receive the cache policy.
    """

    validation_exceptions: ClassVar[tuple[type[Exception], ...]] = (RequestValidationError,)

    def validation_response(self, exc: Exception) -> Response:
        """Return the feature's fixed, input-free validation response."""
        raise NotImplementedError

    def domain_response(self, exc: Exception) -> Response | None:
        """Translate a known domain exception, or decline with ``None``."""
        return None

    def http_exception_response(self, exc: HTTPException) -> Response | None:
        """Optionally render an HTTP exception locally instead of re-raising it."""
        return None

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap FastAPI's handler once, while preserving subclass/mixin order."""
        handler = super().get_route_handler()

        async def sensitive(request: Request) -> Response:
            try:
                # A flow's domain refusal is an HTTP one here, as it is for the app.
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


__all__ = ["SensitiveRoute", "encodable_json_response", "no_store", "no_store_exception"]

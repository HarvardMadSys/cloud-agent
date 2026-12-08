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
    from collections.abc import Callable, Coroutine, Mapping, Sequence

    from fastapi import Request, Response

#: The most errors one validation answer lists. A form sends far fewer fields,
#: and a person corrects the first errors first; past this, an answer that
#: listed every error would grow with the body that was refused.
MAX_LISTED_ERRORS = 100
#: The most steps of an error's location an answer gives. The schemas' own
#: locations are far shorter, but one can be as deep as the body it names; a
#: deeper one keeps this many steps and ends with a step :data:`CUT`.
MAX_LOCATION_STEPS = 16
#: The longest step of an error's location an answer gives whole. A step can be
#: a name the request chose, a body key or a query parameter's; a longer one is
#: cut to this many characters and ends with :data:`CUT`.
MAX_LOCATION_STEP_CHARS = 200
#: The longest message an answer gives whole, cut the same way. The messages
#: the schemas word are shorter; a validator's own can name what it refused.
MAX_MESSAGE_CHARS = 500
#: What ends a step, a location or a message an answer cut short.
CUT = "\u2026"


def _whole_or_cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + CUT


def _location(loc: Sequence[str | int]) -> list[str | int]:
    """``loc`` with each long step cut, and cut itself after its first steps if deep."""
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

    At most :data:`MAX_LISTED_ERRORS` entries, in the order validation found
    them; with more, a last entry of the same shape says how many were found.
    A long step, a deep location and a long message are cut short. ``message``
    words an error's ``msg`` for a route that words its own.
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
    return encodable_json_response({"detail": input_free_errors(errors)}, status_code=422)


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

    For a validation answer, where each error is names the body's own keys.
    JSON can carry half a surrogate pair, but Starlette writes UTF-8, which
    cannot encode one: the answer would fail as it was written, and the 422
    would be answered as a 500.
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


__all__ = [
    "CUT",
    "MAX_LISTED_ERRORS",
    "MAX_LOCATION_STEPS",
    "MAX_LOCATION_STEP_CHARS",
    "MAX_MESSAGE_CHARS",
    "SensitiveRoute",
    "encodable_json_response",
    "input_free_errors",
    "no_store",
    "no_store_exception",
    "validation_answer",
]

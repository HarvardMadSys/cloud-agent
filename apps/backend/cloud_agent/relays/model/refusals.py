"""What the model relay answers a request it does not forward.

An agent's CLI reads the refusal as it reads its provider's errors, so each takes the error form of
the API that its path belongs to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi.responses import JSONResponse, Response

from cloud_agent.domain.operator_models import is_messages_path
from cloud_agent.relays.limits import RETRY_AFTER_S

if TYPE_CHECKING:
    from starlette.types import Scope

    from cloud_agent.relays.limits import RelayBusy

_ANTHROPIC_TYPES = {
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    408: "timeout_error",
    413: "request_too_large",
    415: "invalid_request_error",
    429: "rate_limit_error",
    400: "invalid_request_error",
}


class Refused(Exception):
    """This request is not forwarded; ``code`` names why, and ``retry_after`` when to try again.

    ``lasting`` says that trying again does not help, which Claude Code reads from the header.
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retry_after: int | None = None,
        lasting: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers: dict[str, str] = {}
        if retry_after is not None:
            self.headers["Retry-After"] = str(retry_after)
        if lasting:
            self.headers["X-Should-Retry"] = "false"


def busy(past: RelayBusy) -> Refused:
    """The refusal of a request past one of the relay's limits."""
    return Refused(429, "relay_busy", past.message, retry_after=RETRY_AFTER_S)


def refusal(path: str, refused: Refused) -> Response:
    """A refusal in the error dialect of the API the path belongs to."""
    body: dict[str, Any]
    if is_messages_path(path):
        body = {
            "type": "error",
            "error": {
                "type": _ANTHROPIC_TYPES.get(refused.status, "api_error"),
                "message": refused.message,
                "code": refused.code,
            },
        }
    else:
        body = {
            "error": {
                "message": refused.message,
                "type": "cloud_agent_model_relay",
                "param": None,
                "code": refused.code,
            }
        }
    return JSONResponse(body, status_code=refused.status, headers=refused.headers)


def path_as_sent(scope: Scope) -> str:
    """The path exactly as it was sent, without its query."""
    return (scope.get("raw_path") or b"/").split(b"?", 1)[0].decode("latin-1")


def database_unavailable_response(scope: Scope) -> Response:
    """The relay's answer while its database is out of reach: a refusal to retry."""
    return refusal(
        path_as_sent(scope),
        Refused(
            503,
            "relay_unavailable",
            "The model relay is briefly unavailable. Try again shortly.",
            retry_after=RETRY_AFTER_S,
        ),
    )

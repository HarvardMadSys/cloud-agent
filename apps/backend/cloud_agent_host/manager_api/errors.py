"""How the sandbox manager answers a request no route answered itself."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from cloud_agent_host.runtimes import RuntimeEffortUnsupportedError, RuntimeMCPUnavailableError
from cloud_agent_host.session_lifecycle import OWNER_READABLE_HEADER

if TYPE_CHECKING:
    from fastapi import FastAPI, Request


async def safe_environment_validation(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Name a rejected field and why, never the value it carried."""
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
                for error in exc.errors()
                if error["type"] != "value_error"
            ]
            or "Invalid sandbox manager request fields or environment limits"
        },
    )


async def runtime_refused(_request: Request, exc: Exception) -> JSONResponse:
    """Answer a runtime's deliberate refusal with the runtime's own reason."""
    return JSONResponse(
        status_code=422,
        content={"detail": str(exc)[:300]},
        headers={OWNER_READABLE_HEADER: "1"},
    )


async def unexpected_failure(request: Request, exc: Exception) -> JSONResponse:
    """Name the exception's type and the route, which find it in this log.

    Its message stays here: this answer can reach the owner's browser.
    """
    route = getattr(request.scope.get("route"), "path", None) or "an unknown route"
    return JSONResponse(
        status_code=500,
        content={
            "detail": (
                "sandbox manager failed unexpectedly "
                f"({type(exc).__name__} in {request.method} {route})"
            )
        },
    )


def install_error_handlers(app: FastAPI) -> None:
    """Register the sandbox manager's answers for validation, refusals and the unexpected."""
    app.add_exception_handler(RequestValidationError, safe_environment_validation)  # type: ignore[arg-type]
    for refusal in (RuntimeMCPUnavailableError, RuntimeEffortUnsupportedError):
        app.add_exception_handler(refusal, runtime_refused)
    app.add_exception_handler(Exception, unexpected_failure)

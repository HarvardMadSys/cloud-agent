"""The sandbox manager's failures, as the bounded owner-facing errors."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.api.errors import typed_error

if TYPE_CHECKING:
    from fastapi import HTTPException

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError


def sandbox_manager_status(exc: SandboxManagerError) -> int:
    """The status an owner is answered: what they can act on, else 503.

    A manager's 401 or 403 is about the control plane's own token. Passed on, it would tell the
    browser that the owner's session ended.
    """
    return exc.status_code if exc.status_code in {400, 404, 408, 409, 413, 429} else 503


def _sandbox_manager_http_error(exc: SandboxManagerError) -> HTTPException:
    """Map private sandbox manager failures onto bounded owner-facing errors."""
    missing_workspace = _workspace_not_materialized(exc)
    status = 409 if missing_workspace else sandbox_manager_status(exc)
    message = "This chat has no retained workspace." if missing_workspace else exc.message
    return typed_error(status, "workspace_unavailable", message)


def _workspace_not_materialized(exc: SandboxManagerError) -> bool:
    """Recognize the shared-only sandbox manager's missing-workspace response."""
    return exc.status_code == 404 and exc.message == "shared chat workspace is not materialized"

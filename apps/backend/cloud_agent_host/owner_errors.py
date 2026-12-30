"""Which part of an error a sandbox's owner may read, and where the rest goes.

An error on this host may quote Docker, the host's files, the agent's CLI or an internal address.
Its text reaches an owner only if it was written for one; the cause of any other goes to this
host's log.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.source_preparation import (
    CheckoutTooLarge,
    RepositoryNotFetched,
    WorkspaceUnreadable,
)
from cloud_agent_shared.errors import SourceRefused

if TYPE_CHECKING:
    from cloud_agent_shared.secret_redaction import SecretRedactor

logger = get_logger("cloud_agent_host.runner")

#: Errors raised in this process whose whole message is written for the owner.
_OWNER_READABLE = (
    CheckoutTooLarge,
    RepositoryNotFetched,
    RetainedChatLost,
    SessionBusy,
    SessionLeaseLost,
    SourceRefused,
    WorkspaceUnreadable,
)
#: The most of a hidden cause one log record holds.
_LOGGED_CAUSE_CHARS = 2000


def owner_text(exc: BaseException) -> str | None:
    """The message of a failure whose text is written for the owner; ``None`` for any other."""
    if isinstance(exc, SandboxManagerError):
        return exc.message if exc.owner_readable else None
    return str(exc) if isinstance(exc, _OWNER_READABLE) else None


def control_plane_failure(exc: Exception) -> str | None:
    """What the owner reads of a control-plane request that failed; ``None`` for any other error.

    Httpx names the URL it called in every status error, which is this deployment's internal
    control-plane address.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return f"the control plane answered HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TransportError):
        return "the control plane did not answer"
    return None


def log_hidden_cause(
    exc: BaseException, *, stage: str, job_id: str, redactor: SecretRedactor
) -> None:
    """Log what the owner is not told about a failure, if anything, on one line and masked."""
    # The owner reads which fetch failed, or that a repository is unreadable. What Git or the
    # sandbox said is the cause.
    hidden = exc.__cause__ if isinstance(exc, RepositoryNotFetched | WorkspaceUnreadable) else exc
    if hidden is None or owner_text(hidden) is not None:
        return
    log_hidden_text(
        str(hidden), error_type=type(hidden).__name__, stage=stage, job_id=job_id, redactor=redactor
    )


def log_hidden_text(
    text: str, *, error_type: str, stage: str, job_id: str, redactor: SecretRedactor
) -> None:
    """Log the text of a failure the owner reads only a fixed reason for."""
    logger.warning(
        "run failed: stage=%s job_id=%s %s: %r",
        stage,
        job_id,
        error_type,
        # Masked before it is cut, so the cut splits no value.
        redactor.head(text, _LOGGED_CAUSE_CHARS),
        extra={"event": "run_failure_cause", "job_id": job_id, "error_type": error_type},
    )

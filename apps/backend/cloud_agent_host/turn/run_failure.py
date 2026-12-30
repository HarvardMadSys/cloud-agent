"""What a failed run tells its chat's owner, and where the cause goes instead.

An error raised while a turn runs may quote Docker, the host or the agent's CLI, and a run's
recorded reason reaches the owner's chat. Only text written for the owner is recorded there; the
cause of any other failure goes to this host's log.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import httpx

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.source_preparation import (
    CheckoutTooLarge,
    RepositoryNotFetched,
    SandboxGitError,
    WorkspaceDamaged,
)
from cloud_agent_shared.errors import SourceRefused

if TYPE_CHECKING:
    from cloud_agent_shared.secret_redaction import SecretRedactor

logger = get_logger("cloud_agent_host.runner")

#: The recorded reasons that replace a hidden one. ``FAILURE_PATTERNS`` in
#: ``cloud_agent.domain.turn_failures`` and the web app's ``ownerFailureMessage`` match them.
SANDBOX_NOT_PREPARED = "sandbox could not be prepared for this message"
AGENT_NOT_STARTED = "agent could not be started for this message"
SANDBOX_PROCESSES_FULL = "sandbox has no process left for this message"
SANDBOX_DISK_FULL = "sandbox has no disk space left for this message"
SANDBOX_FAILED = "sandbox failed: the response could not be finished"
SERVER_AWAY = (
    "The server could not run this message: its sandbox service gave no answer for 15 minutes. "
    "Send the message again."
)
SANDBOX_SERVICE_SILENT = "sandbox service stopped responding before the response finished"
UNEXPECTED = "shared live chat failed unexpectedly"

#: Errors raised in this process whose whole message is written for the owner.
_OWNER_READABLE = (
    CheckoutTooLarge,
    RepositoryNotFetched,
    RetainedChatLost,
    SessionBusy,
    SessionLeaseLost,
    SourceRefused,
    WorkspaceDamaged,
)
#: Errors a command in the sandbox can end in. A checkout on the host's own disk raises others.
_FROM_SANDBOX = (DriverError, SandboxError, SandboxGitError, SandboxManagerError)
_NO_DISK_SPACE = re.compile(r"no space left on device|disk quota exceeded", re.IGNORECASE)
#: Docker writes this before an error of its own, which is about the host's disk.
_FROM_DOCKER = "error response from daemon"
#: The most of a hidden cause one log record holds.
_LOGGED_CAUSE_CHARS = 2000


def owner_text(exc: BaseException) -> str | None:
    """The message of a failure whose text is written for the owner; ``None`` for any other."""
    if isinstance(exc, SandboxManagerError):
        return exc.message if exc.owner_readable else None
    return str(exc) if isinstance(exc, _OWNER_READABLE) else None


def from_sandbox(exc: BaseException) -> bool:
    """Whether a command in the sandbox may have failed, whose text the owner does not read."""
    return isinstance(exc, _FROM_SANDBOX) and owner_text(exc) is None


def out_of_disk_space(exc: BaseException) -> bool:
    """Whether a command in the sandbox found a disk full, its own or another."""
    text = str(exc)
    return (
        from_sandbox(exc)
        and _NO_DISK_SPACE.search(text) is not None
        and _FROM_DOCKER not in text.lower()
    )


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


def with_reason(failure: str, reason: str | None) -> str:
    """``failure``, followed by its reason when the owner may read one."""
    return failure if reason is None else f"{failure}: {reason}"


def log_hidden_cause(
    exc: BaseException, *, stage: str, job_id: str, redactor: SecretRedactor
) -> None:
    """Log what the owner is not told about a failure, if anything, on one line and masked."""
    # The owner reads which fetch failed, and Git's own words are the cause.
    hidden = exc.__cause__ if isinstance(exc, RepositoryNotFetched) else exc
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

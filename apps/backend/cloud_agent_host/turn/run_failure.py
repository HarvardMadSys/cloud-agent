"""What a failed run tells its chat's owner, and where the cause goes instead.

An error raised while a turn runs may quote Docker, the host or the agent's CLI, and a run's
recorded reason reaches the owner's chat. Only text written for the owner is recorded there; the
cause of any other failure goes to this host's log (:mod:`cloud_agent_host.owner_errors`).
"""

from __future__ import annotations

import re

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.owner_errors import owner_text
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.source_preparation import SandboxGitError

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

#: Errors a command in the sandbox can end in. A checkout on the host's own disk raises others.
_FROM_SANDBOX = (DriverError, SandboxError, SandboxGitError, SandboxManagerError)
_NO_DISK_SPACE = re.compile(r"no space left on device|disk quota exceeded", re.IGNORECASE)
#: Docker writes this before an error of its own, which is about the host's disk.
_FROM_DOCKER = "error response from daemon"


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


def with_reason(failure: str, reason: str | None) -> str:
    """``failure``, followed by its reason when the owner may read one."""
    return failure if reason is None else f"{failure}: {reason}"

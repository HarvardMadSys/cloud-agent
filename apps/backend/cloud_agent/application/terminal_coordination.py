"""Control-plane recovery for terminal sessions left behind by settled jobs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

if TYPE_CHECKING:
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

logger = get_logger(__name__)


async def resume_settled_terminal(
    workspace_id: str,
    *,
    job_id: str,
    sandbox_manager: SandboxManagerClient | None,
) -> bool:
    """Resume one settled workspace and report whether its owner confirmed it.

    No sandbox manager is a failure: clearing the durable marker without reaching
    the owner would turn a routing fault into silent state loss. A workspace its
    manager no longer holds has no terminal left to resume.
    """
    if sandbox_manager is None:
        return False
    try:
        await sandbox_manager.resume_settled_terminals(workspace_id, job_id=job_id)
    except SandboxManagerError as exc:
        if exc.workspace_gone:
            return True
        logger.warning(
            "agent_terminal_settled_resume_failed",
            exc_info=True,
            extra={
                "event": "agent_terminal_settled_resume_failed",
                "job_id": job_id,
                "workspace_id": workspace_id,
            },
        )
        return False
    return True

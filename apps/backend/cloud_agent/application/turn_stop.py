"""Hand an owner's Stop to the host running the turn, so the turn stops at once.

The committed ``cancel_requested`` flag is what stops it; the runner may only read
that at its next heartbeat, so this is a best-effort shortcut.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.execution import RUNNING
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_attempt

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import HostPoolRepository

logger = get_logger(__name__)


async def interrupt_stopped_turn(host_pool: HostPoolRepository, job: JobRow) -> bool:
    """Ask the host running ``job``'s current attempt to interrupt its turn now.

    ``job`` is the row as read after the cancel committed. True when the host
    interrupted a turn.
    """
    if job["state"] != RUNNING or not job["cancel_requested"] or job["current_attempt_id"] is None:
        return False
    attempt_id = int(job["current_attempt_id"])
    try:
        sandbox_manager = await sandbox_manager_for_attempt(host_pool, attempt_id)
        if sandbox_manager is None:
            return False
        answer = await sandbox_manager.stop_shared_turn(
            job["thread_id"], owner=f"attempt:{attempt_id}"
        )
    except Exception as exc:  # the Stop has committed; it must still be answered
        logger.warning(
            "agent_stop_interrupt_failed",
            extra={
                "event": "agent_stop_interrupt_failed",
                "job_id": job["id"],
                "error_type": type(exc).__name__,
                "status": exc.status_code if isinstance(exc, SandboxManagerError) else None,
            },
        )
        return False
    return answer.get("interrupted") is True

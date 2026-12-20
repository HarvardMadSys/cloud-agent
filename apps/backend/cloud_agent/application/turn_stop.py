"""Hand an owner's Stop to the host running the turn, so the turn stops at once.

The cancel itself is the job's ``cancel_requested`` flag, which the runner
reads from the answers to its event uploads and heartbeats. A turn waiting on
its model provider uploads nothing between retries, so the runner could take up
to a heartbeat (30 seconds) to hear of it. The control plane therefore also asks
the attempt's sandbox manager to interrupt the turn itself, naming the attempt
the owner stopped (``attempt:<id>``) as it does for a mid-turn message. The CLI
then ends the turn at its own boundary, and the runner settles it as stopped.

Best effort: the flag has committed, and the runner still acts on it however
this request goes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import RUNNING
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_attempt

if TYPE_CHECKING:
    from cloud_agent.ports import HostPoolRepository

logger = get_logger(__name__)


async def interrupt_stopped_turn(host_pool: HostPoolRepository, job: dict[str, Any]) -> bool:
    """Ask the host running ``job``'s current attempt to interrupt its turn now.

    ``job`` is the row as read after the cancel committed. Only a running job
    whose Stop is recorded is interrupted, and only its current attempt's
    turn. True when the host interrupted a turn; False when there was none to
    interrupt, no host to ask, or the request failed (logged).
    """
    attempt_id = job.get("current_attempt_id")
    thread_id = job.get("thread_id")
    if (
        job.get("state") != RUNNING
        or not job.get("cancel_requested")
        or attempt_id is None
        or not thread_id
    ):
        return False
    try:
        sandbox_manager = await sandbox_manager_for_attempt(host_pool, int(attempt_id))
        if sandbox_manager is None:
            return False
        answer = await sandbox_manager.stop_shared_turn(
            str(thread_id), owner=f"attempt:{int(attempt_id)}"
        )
    except Exception as exc:  # the Stop has committed; it must still be answered
        logger.warning(
            "agent_stop_interrupt_failed",
            extra={
                "event": "agent_stop_interrupt_failed",
                "job_id": job.get("id"),
                "error_type": type(exc).__name__,
                "status": exc.status_code if isinstance(exc, SandboxManagerError) else None,
            },
        )
        return False
    return answer.get("interrupted") is True

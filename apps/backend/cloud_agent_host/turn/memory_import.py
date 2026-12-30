"""Give the control plane the notes a chat's CLI keeps in its sandbox, once its turn settled."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.native_memories import keeps_native_memory

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.sandbox_manager_client import SandboxManagerClient

logger = get_logger("cloud_agent_host.runner")


def give_native_memories(
    job: ClaimedJob, supervisor: SandboxManagerClient, control: ControlPlane, token: str
) -> None:
    """Give the control plane the notes the chat's CLI keeps, to import as memory.

    Anything but a lost lease leaves the notes where they are, for the next settled turn; only
    the error's type is logged.
    """
    has_repo_or_project = bool(job.repo or getattr(job, "repositories", ()))
    if (
        not job.native_memory_import
        or not keeps_native_memory(job.runtime)
        or not has_repo_or_project
    ):
        return
    try:
        answer = supervisor.capture_native_memories(job.thread_id, token=token)
        notes = answer.get("notes")
        if not isinstance(notes, list) or not notes:
            return
        outcome = control.import_native_memories(runtime=job.runtime, notes=notes)
        logger.info(
            "sandbox notes given to the control plane",
            extra={
                "event": "native_memories_given",
                "job_id": job.job_id,
                "notes": len(notes),
                "imported": outcome.get("imported"),
            },
        )
    except LeaseLost:
        raise
    except Exception as exc:
        logger.warning(
            "sandbox notes were not given to the control plane",
            extra={
                "event": "native_memories_not_given",
                "job_id": job.job_id,
                "error_type": type(exc).__name__,
            },
        )

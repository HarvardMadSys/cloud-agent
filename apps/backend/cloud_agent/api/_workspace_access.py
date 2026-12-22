"""Sandbox Manager access to the retained per-chat workspace."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from cloud_agent.api.errors import typed_error
from cloud_agent.api.workspace_errors import (
    _sandbox_manager_http_error,
)
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    hydrate_shared_sandbox_manager,
    sandbox_manager_for_host,
    sandbox_manager_for_job,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from fastapi import HTTPException

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import HostPoolRepository, SandboxRepository
    from cloud_agent.ports.sandbox import TerminalControlRoute
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient


class _WorkspaceAccessStorage(Protocol):
    host_pool: HostPoolRepository
    sandbox: SandboxRepository


#: Groups held only by a checkpoint until a turn recreates them; a workspace request could
#: register the group as new.
_RESTORE_STATES = frozenset({"cold", "restoring"})


def _workspace_restoring() -> HTTPException:
    return typed_error(
        409,
        "workspace_restoring",
        "This workspace is moving to another server. "
        "Send a message to continue the chat; the files return with it.",
    )


def _workspace_host_removed() -> HTTPException:
    return typed_error(
        409,
        "workspace_unavailable",
        "This workspace is on a server that has been removed. "
        "It is available again only if that server is added back.",
    )


async def fence_workspace_start(store: _WorkspaceAccessStorage, job: JobRow) -> int | None:
    """Fence a request that may start the chat's stopped container.

    Counting the start before the request leaves stops the last checkpoint from covering a group
    whose files are about to change. A group only a checkpoint holds, or on a host that left the
    pool, is refused. Returns the new ``start_seq``, which the request must hand the sandbox
    manager: ``job`` was read before the fence, so its own is one behind.
    """
    thread_id = job.get("thread_id")
    if not thread_id:
        return None
    fenced = await store.sandbox.fence_workspace_start(thread_id=str(thread_id))
    if fenced is None:
        return None
    state, start_seq = fenced
    if state in _RESTORE_STATES:
        raise _workspace_restoring()
    if state == "host_revoked":
        raise _workspace_host_removed()
    return start_seq


_TERMINAL_ID_PATTERN = r"^term_[A-Za-z0-9_-]{1,80}$"


def _workspace_id(job: Mapping[str, Any]) -> str:
    """Address the chat member inside its retained shared container."""
    thread_id = job.get("thread_id")
    if not thread_id:
        raise typed_error(409, "workspace_unavailable", "This chat has no retained workspace.")
    return str(thread_id)


async def _sandbox_manager_for_job(
    store: _WorkspaceAccessStorage,
    job: JobRow,
) -> SandboxManagerClient | None:
    """Resolve the owning sandbox manager and restore shared aliases before use."""
    start_seq = await fence_workspace_start(store, job)
    sandbox_manager = await sandbox_manager_for_job(store.host_pool, job["id"])
    try:
        return await hydrate_shared_sandbox_manager(job, sandbox_manager, start_seq=start_seq)
    except SandboxManagerError as exc:
        raise _sandbox_manager_http_error(exc) from exc


def _terminal_control_manager(route: TerminalControlRoute) -> SandboxManagerClient | None:
    """The manager an attached terminal's input, resize or kill goes to as it is.

    None of the three can start the container, so they skip the start fence and the manifest
    registration. ``None`` sends the call the general way.
    """
    if (
        route.group_state is None
        or route.group_state in _RESTORE_STATES
        or route.host_revoked
        or route.terminal_resume_pending
        or route.host is None
    ):
        return None
    return sandbox_manager_for_host(route.host)


def _workspace_not_ready() -> HTTPException:
    return typed_error(
        409,
        "workspace_not_ready",
        "The workspace is temporarily locked while the agent prepares or saves it.",
    )


def _require_workspace_started(job: JobRow) -> None:
    """Refuse plainly a chat that never had a sandbox and no longer waits for one.

    The chat's state decides, not the addressed turn's: a chat with any turn still queued is
    waiting for its sandbox.
    """
    if (
        job.get("thread_sandbox") is None
        and job.get("state") in TERMINAL_STATES
        and job.get("conversation_state") not in ("queued", "running")
    ):
        raise typed_error(
            409,
            "workspace_not_started",
            "This chat never started a workspace: none of its turns ran. "
            "Send a message to start one.",
        )


def _require_workspace_sandbox(job: JobRow) -> None:
    """Refuse a workspace request of a chat that has no sandbox yet."""
    _require_workspace_started(job)
    if job.get("thread_sandbox") is None:
        raise _workspace_not_ready()

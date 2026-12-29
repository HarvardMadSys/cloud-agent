"""Sandbox Manager access to the retained per-chat workspace."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING, Protocol

from cloud_agent.api.errors import typed_error
from cloud_agent.api.workspace_errors import (
    _sandbox_manager_http_error,
)
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SHARED_SANDBOX_TIMEOUT_S,
    SandboxManagerError,
)
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    container_not_made,
    hydrate_shared_sandbox_manager,
    sandbox_manager_for_host,
)
from cloud_agent_shared.owner_requests import WorkspaceGate

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from fastapi import HTTPException

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import SandboxRepository
    from cloud_agent.ports.sandbox import TerminalControlRoute
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient


class _WorkspaceAccessStorage(Protocol):
    sandbox: SandboxRepository


#: Groups held only by a checkpoint until a turn recreates them; a workspace request could
#: register the group as new.
_RESTORE_STATES = frozenset({"cold", "restoring"})

#: A chat's registrations under way. The server holds one, and so a connection to it, while the
#: chat's sandbox starts or stops. It takes them one after the other: more would only wait there.
_REGISTRATIONS = WorkspaceGate(4)
#: A server's registrations under way, those of four such chats. Beside the owners' requests
#: (``MAX_OWNER_REQUESTS``) they leave twenty of the pool's hundred connections to other calls.
_SERVER_REGISTRATIONS = WorkspaceGate(16)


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


def _workspace_moved() -> HTTPException:
    return typed_error(
        409,
        "workspace_not_ready",
        "This workspace has just moved to another server. Try again.",
    )


async def fence_workspace_start(store: _WorkspaceAccessStorage, job: JobRow) -> int | None:
    """Fence a request that may start the chat's stopped container.

    Counting the start before the request leaves stops the last checkpoint from covering a group
    whose files are about to change. A group only a checkpoint holds, or on a host that left the
    pool, is refused. So is one another host took after ``job`` was read: the request is about to
    go to the host ``job`` names, whose container is no longer the chat's. Returns the new
    ``start_seq``, which the request must hand the sandbox manager: ``job`` was read before the
    fence, so its own is one behind.

    The restore point is gone from here on, and only a stop of the started container brings a new
    one. So it is the last step before the request (:func:`_fenced_sandbox_manager`).
    """
    thread_id = job.get("thread_id")
    sandbox = job.get("thread_sandbox")
    if not thread_id or sandbox is None:
        return None
    fenced = await store.sandbox.fence_workspace_start(
        thread_id=str(thread_id),
        host=str(sandbox["host"]),
        generation=int(sandbox["generation"]),
    )
    if fenced is None:
        return None
    state, start_seq = fenced
    if state in _RESTORE_STATES:
        raise _workspace_restoring()
    if state == "host_revoked":
        raise _workspace_host_removed()
    if state == "moved":
        raise _workspace_moved()
    return start_seq


_TERMINAL_ID_PATTERN = r"^term_[A-Za-z0-9_-]{1,80}$"


def _workspace_id(job: Mapping[str, Any]) -> str:
    """Address the chat member inside its retained shared container."""
    thread_id = job.get("thread_id")
    if not thread_id:
        raise typed_error(409, "workspace_unavailable", "This chat has no retained workspace.")
    return str(thread_id)


async def _registered_sandbox_manager(
    store: _WorkspaceAccessStorage,
    job: JobRow,
) -> SandboxManagerClient | None:
    """The owning sandbox manager, once it answered and knows the chat's group.

    Counts no start, so it serves as it is every request that cannot start the container, such as
    listing the terminals: a start counted for one would leave the run's checkpoint one behind the
    group. A group only a checkpoint holds, or on a host that left the pool, is refused, and so is
    one another host took after ``job`` was read: ``job`` is what the manager is told.
    """
    route = await store.sandbox.terminal_control_route(job_id=job["id"], user_id=job["user_id"])
    if route is None:
        return None
    if route.group_state in _RESTORE_STATES:
        raise _workspace_restoring()
    if route.host_revoked:
        # Hands on a group that a late checkpoint covers, and refuses either way.
        await fence_workspace_start(store, job)
        raise _workspace_host_removed()
    sandbox = job.get("thread_sandbox")
    if route.host is None or sandbox is None:
        return None
    if route.host["host"] != sandbox["host"]:
        raise _workspace_moved()
    if container_not_made(sandbox):
        _require_workspace_started(job)
        raise _workspace_not_ready()
    manager = sandbox_manager_for_host(route.host)
    try:
        async with (
            asyncio.timeout(SHARED_SANDBOX_TIMEOUT_S),
            _REGISTRATIONS.enter(sandbox["sandbox_id"]),
            _SERVER_REGISTRATIONS.enter(sandbox["host"]),
        ):
            return await hydrate_shared_sandbox_manager(job, manager)
    except TimeoutError as exc:
        message = "The chat's sandbox is not answering. Try again in a moment."
        raise typed_error(503, "workspace_unavailable", message) from exc
    except SandboxManagerError as exc:
        raise _sandbox_manager_http_error(exc) from exc


def _fenced_sandbox_manager(
    store: _WorkspaceAccessStorage,
    job: JobRow,
    sandbox_manager: SandboxManagerClient,
) -> SandboxManagerClient:
    """``sandbox_manager`` for the next request, which may start the chat's container."""
    return sandbox_manager.with_start_fence(partial(fence_workspace_start, store, job))


async def _sandbox_manager_for_job(
    store: _WorkspaceAccessStorage,
    job: JobRow,
) -> SandboxManagerClient | None:
    """The owning sandbox manager, for a request that may start the chat's container.

    The start is counted only after the manager answered the registration: a host that is down
    starts nothing, and its chat must keep the restore point another host can take it from. The
    group may be taken while the manager answers, or while the request waits for the chat's
    earlier ones, so the fence is taken last and compares the host again.
    """
    sandbox_manager = await _registered_sandbox_manager(store, job)
    if sandbox_manager is None:
        return None
    return _fenced_sandbox_manager(store, job, sandbox_manager)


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


def _has_workspace(job: JobRow) -> bool:
    """Whether the chat has a sandbox whose container was made."""
    sandbox = job.get("thread_sandbox")
    return sandbox is not None and not container_not_made(sandbox)


def _require_workspace_started(job: JobRow) -> None:
    """Refuse plainly a chat that never had a sandbox and no longer waits for one.

    The chat's state decides, not the addressed turn's: a chat with any turn still queued is
    waiting for its sandbox.
    """
    if (
        not _has_workspace(job)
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
    if not _has_workspace(job):
        raise _workspace_not_ready()

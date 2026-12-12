"""Sandbox Manager access to the retained per-chat workspace.

Resolving the owning sandbox manager, restoring shared aliases, and mapping private
sandbox manager failures onto the bounded owner-facing errors the workspace, job, turn
and worker surfaces all return. The terminal-id pattern travels with it: the
path parameters that name a terminal are validated from here.
"""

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
    from typing import Any

    from fastapi import HTTPException

    from cloud_agent.ports import HostPoolRepository, SandboxRepository
    from cloud_agent.ports.sandbox import TerminalControlRoute
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient


class _WorkspaceAccessStorage(Protocol):
    """What resolving a job's sandbox manager needs from the storage assembly.

    Narrowed to the one capability the shared helpers below actually reach for.
    A helper shared by several routers must not name the aggregator's
    twelve-capability protocol, which is what the design requires and what the
    module boundary makes unavoidable.
    """

    host_pool: HostPoolRepository
    sandbox: SandboxRepository


#: Groups held only by a checkpoint until a turn recreates them. Their host
#: is gone or is still recreating them, and a workspace request would at best
#: fail there and at worst register the group as new.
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


async def fence_workspace_start(store: _WorkspaceAccessStorage, job: dict[str, Any]) -> int | None:
    """Fence a request that may start the chat's stopped container.

    Every workspace operation and terminal opens the container. Counting the
    start before the request leaves stops the last checkpoint from covering a
    group whose files are about to change. A group only a checkpoint holds is
    refused instead: its next turn recreates it. So is a group still on a
    host that has left the pool, which nothing may start any more.

    Returns the new ``start_seq``, which the request must hand the sandbox
    manager (:func:`hydrate_shared_sandbox_manager`). ``job`` was read before
    the fence, so its own sequence is one behind: a run labelled with it would
    end in a checkpoint that never covers the group.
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


def _workspace_id(job: dict[str, Any]) -> str:
    """Address the chat member inside its retained shared container."""
    thread_id = job.get("thread_id")
    if not thread_id:
        raise typed_error(409, "workspace_unavailable", "This chat has no retained workspace.")
    return str(thread_id)


async def _sandbox_manager_for_job(
    store: _WorkspaceAccessStorage,
    job: dict[str, Any],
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

    None of the three can start the container: the manager only finds the
    terminal in its memory. So they skip both steps of
    :func:`_sandbox_manager_for_job`: the start fence, a write to the group's
    row, and the manifest registration, a second trip over the host tunnel.
    ``None`` sends the call the general way, which answers as it always has:
    the chat has no group, a checkpoint holds it, its host was removed, a
    settled turn's terminals still wait to be resumed, or no manager is
    reachable.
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


def _require_workspace_started(job: dict[str, Any]) -> None:
    """Refuse plainly a chat that never had a sandbox and no longer waits for one.

    A chat's sandbox is made when a host first takes one of its turns. A chat
    whose turns all ended before that (stopped while queued, or refused before
    a host took them) has no workspace for a terminal or a file to be in, and
    nothing is preparing one: it is not locked, and no sandbox manager is
    missing. A chat with a turn still queued is waiting for its sandbox, and
    is answered as before, whichever of its turns the request names: an earlier
    turn stopped before it ran belongs to the same chat, whose next message is
    already on its way. The chat's state decides, not the addressed turn's.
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


def _require_workspace_sandbox(job: dict[str, Any]) -> None:
    """Refuse a workspace request of a chat that has no sandbox yet.

    One that never started a workspace is told so
    (:func:`_require_workspace_started`). One whose turn is still waiting for
    its sandbox is answered as its Terminal is, not ready yet, rather than
    that it has no sandbox manager: no host has taken the turn so far.
    """
    _require_workspace_started(job)
    if job.get("thread_sandbox") is None:
        raise _workspace_not_ready()

"""A chat's workspace on its host, opened for one request of the chat's owner.

Each request goes the same way: the owner's access to the chat's repositories, the state of its
sandbox, the group's registration at its host, the start fence, and the request. The registration
starts nothing. The client takes the fence just before it sends the first request that may start
the container: a host that is down starts nothing, and its chat must keep the restore point another
host can take it from. The group may be taken while the host answers, or while the request waits
for the chat's earlier ones, so the fence compares the host again.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.workspace_repositories import (
    WorkspaceRepositories,
    open_repositories,
    require_every_repository,
)
from cloud_agent.domain.errors import Refused, Unavailable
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
from cloud_agent_shared.contract.manager_members import WORKSPACE_MISSING
from cloud_agent_shared.owner_requests import WorkspaceGate

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import BaseModel

    from cloud_agent.domain.errors import RefusalKind
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import SandboxRepository, SourceControlRepository
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent_shared.contract.call import Call


class _SandboxStorage(Protocol):
    sandbox: SandboxRepository


class _WorkspaceStorage(_SandboxStorage, Protocol):
    source_control: SourceControlRepository


#: Groups held only by a checkpoint until a turn recreates them; a workspace request could
#: register the group as new.
RESTORE_STATES = frozenset({"cold", "restoring"})

#: A chat's registrations under way. The server holds one, and so a connection to it, while the
#: chat's sandbox starts or stops. It takes them one after the other: more would only wait there.
_REGISTRATIONS = WorkspaceGate(4)
#: A server's registrations under way, those of four such chats. Beside the owners' requests
#: (``MAX_OWNER_REQUESTS``) they leave twenty of the pool's hundred connections to other calls.
_SERVER_REGISTRATIONS = WorkspaceGate(16)


def workspace_restoring() -> Refused:
    """The refusal of a chat whose files only a checkpoint holds."""
    return Refused(
        "conflict",
        "workspace_restoring",
        "This workspace is moving to another server. "
        "Send a message to continue the chat; the files return with it.",
    )


def workspace_host_removed() -> Refused:
    """The refusal of a chat whose server left the pool."""
    return Refused(
        "conflict",
        "workspace_unavailable",
        "This workspace is on a server that has been removed. "
        "It is available again only if that server is added back.",
    )


def _workspace_moved() -> Refused:
    return Refused(
        "conflict",
        "workspace_not_ready",
        "This workspace has just moved to another server. Try again.",
    )


class WorkspaceNotReady(Refused):
    """The chat has no sandbox yet, or one whose files are not to be changed now."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "workspace_not_ready",
            "The workspace is temporarily locked while the agent prepares or saves it.",
        )


#: What a terminal and a save say when no host is known.
NO_LIVE_HOST = "This deployment has no live sandbox manager."


class NoWorkspaceHost(Refused):
    """No host is known that has the chat's workspace."""

    def __init__(self, message: str = "This chat has no owning sandbox manager.") -> None:
        super().__init__("conflict", "workspace_unavailable", message)


def workspace_missing(exc: SandboxManagerError) -> bool:
    """Whether the host answered that it does not have the chat's workspace."""
    return exc.refused_with(WORKSPACE_MISSING)


#: What an owner can act on. A host's 401 or 403 is about the control plane's own token: passed
#: on, it would tell the browser that the owner's session ended.
_KIND_OF_STATUS: dict[int, RefusalKind] = {
    400: "invalid",
    404: "not_found",
    408: "timed_out",
    409: "conflict",
    413: "too_large",
    429: "limited",
}


def host_failure(exc: SandboxManagerError) -> Refused | Unavailable:
    """What the owner is told when the chat's host does not do a request."""
    if workspace_missing(exc):
        return Refused("conflict", "workspace_unavailable", "This chat has no retained workspace.")
    kind = _KIND_OF_STATUS.get(exc.status_code)
    if kind is None:
        return Unavailable("workspace_unavailable", exc.message)
    return Refused(kind, "workspace_unavailable", exc.message)


async def fence_workspace_start(store: _SandboxStorage, job: JobRow) -> int | None:
    """Fence a request that may start the chat's stopped container.

    Counting the start before the request leaves stops the last checkpoint from covering a group
    whose files are about to change. A group only a checkpoint holds, or on a host that left the
    pool, is refused. So is one another host took after ``job`` was read: the request is about to
    go to the host ``job`` names, whose container is no longer the chat's. Returns the new
    ``start_seq``, which the request must hand the sandbox manager: ``job`` was read before the
    fence, so its own is one behind.

    The restore point is gone from here on, and only a stop of the started container brings a new
    one. So it is the last step before the request.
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
    if state in RESTORE_STATES:
        raise workspace_restoring()
    if state == "host_revoked":
        raise workspace_host_removed()
    if state == "moved":
        raise _workspace_moved()
    return start_seq


def chat_workspace_id(job: Mapping[str, Any]) -> str:
    """Address the chat member inside its retained shared container."""
    thread_id = job.get("thread_id")
    if not thread_id:
        raise Refused("conflict", "workspace_unavailable", "This chat has no retained workspace.")
    return str(thread_id)


async def registered_host(store: _SandboxStorage, job: JobRow) -> SandboxManagerClient | None:
    """The chat's host, once it answered and knows the chat's group.

    Its client counts no start, so it is only for a request that cannot start the container: a
    start counted for one would leave the run's checkpoint one behind the group. A group only a
    checkpoint holds, or on a host that left the pool, is refused, and so is one another host took
    after ``job`` was read: ``job`` is what the host is told.
    """
    route = await store.sandbox.terminal_control_route(job_id=job["id"], user_id=job["user_id"])
    if route is None:
        return None
    if route.group_state in RESTORE_STATES:
        raise workspace_restoring()
    if route.host_revoked:
        # Hands on a group that a late checkpoint covers, and refuses either way.
        await fence_workspace_start(store, job)
        raise workspace_host_removed()
    sandbox = job.get("thread_sandbox")
    if route.host is None or sandbox is None:
        return None
    if route.host["host"] != sandbox["host"]:
        raise _workspace_moved()
    if container_not_made(sandbox):
        require_workspace_started(job)
        raise WorkspaceNotReady
    host = sandbox_manager_for_host(route.host)
    try:
        async with (
            asyncio.timeout(SHARED_SANDBOX_TIMEOUT_S),
            _REGISTRATIONS.enter(sandbox["sandbox_id"]),
            _SERVER_REGISTRATIONS.enter(sandbox["host"]),
        ):
            return await hydrate_shared_sandbox_manager(job, host)
    except TimeoutError as exc:
        message = "The chat's sandbox is not answering. Try again in a moment."
        raise Unavailable("workspace_unavailable", message) from exc
    except SandboxManagerError as exc:
        raise host_failure(exc) from exc


def _has_workspace(job: JobRow) -> bool:
    """Whether the chat has a sandbox whose container was made."""
    sandbox = job.get("thread_sandbox")
    return sandbox is not None and not container_not_made(sandbox)


def require_workspace_started(job: JobRow) -> None:
    """Refuse plainly a chat that never had a sandbox and no longer waits for one.

    The chat's state decides, not the addressed turn's: a chat with any turn still queued is
    waiting for its sandbox.
    """
    if (
        not _has_workspace(job)
        and job.get("state") in TERMINAL_STATES
        and job.get("conversation_state") not in ("queued", "running")
    ):
        raise Refused(
            "conflict",
            "workspace_not_started",
            "This chat never started a workspace: none of its turns ran. "
            "Send a message to start one.",
        )


def require_workspace_sandbox(job: JobRow) -> None:
    """Refuse a workspace request of a chat that has no sandbox yet."""
    require_workspace_started(job)
    if not _has_workspace(job):
        raise WorkspaceNotReady


async def require_files_ready(job: JobRow, store: _SandboxStorage) -> None:
    """Refuse a change of the files while the chat's sandbox prepares, stops, moves or forks."""
    require_workspace_sandbox(job)
    thread_id = job.get("thread_id")
    if not thread_id or not await store.sandbox.thread_files_ready(thread_id=str(thread_id)):
        raise WorkspaceNotReady


@dataclass(frozen=True, slots=True)
class ChatWorkspace:
    """One chat's workspace, open for one request."""

    #: Names the workspace to its host.
    id: str
    #: The chat's host, which knows its group. Its client counts a start just before the first
    #: request that may start the container, and none for the others.
    host: SandboxManagerClient
    repositories: WorkspaceRepositories

    @classmethod
    async def open(
        cls,
        job: JobRow,
        user: dict[str, Any],
        *,
        store: _WorkspaceStorage,
        app_credentials: Any | None,
        path: str | None = None,
        whole: bool = False,
        changes_files: bool = False,
    ) -> ChatWorkspace:
        """Check that its owner may use the workspace now, and find it on its host.

        One open repository is enough, whose folder then has to be that of ``path``. A request
        that reaches the ``whole`` workspace needs every one. One that ``changes_files`` is refused
        while the sandbox prepares, stops, moves or forks.
        """
        check = require_every_repository if whole else open_repositories
        repositories = await check(job=job, user=user, store=store, app_credentials=app_credentials)
        if path is not None:
            repositories.require_open(path)
        if changes_files:
            await require_files_ready(job, store)
        else:
            require_workspace_sandbox(job)
        return await cls.at_host(job, repositories, store)

    @classmethod
    async def at_host(
        cls, job: JobRow, repositories: WorkspaceRepositories, store: _SandboxStorage
    ) -> ChatWorkspace:
        """The second half of :meth:`open`, for a request that checked the access itself."""
        host = await registered_host(store, job)
        if host is None:
            raise NoWorkspaceHost
        return cls(
            chat_workspace_id(job),
            host.with_start_fence(partial(fence_workspace_start, store, job)),
            repositories,
        )

    async def ask[Request: BaseModel](
        self,
        call: Call[Request, Any],
        request: Request,
        *,
        in_query: BaseModel | None = None,
        profiling: Mapping[str, Any] | None = None,
        **path_values: str,
    ) -> dict[str, Any]:
        """What the chat's host answers to ``request``: the fields that it sent."""
        answer = await self.host.send(
            call,
            request,
            in_query=in_query,
            profiling=profiling,
            workspace_id=self.id,
            **path_values,
        )
        return answer.model_dump(exclude_unset=True)

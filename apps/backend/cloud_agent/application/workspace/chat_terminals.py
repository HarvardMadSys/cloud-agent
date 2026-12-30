"""A chat's terminals, opened for its owner's requests, and closed once the access behind them ends.

A terminal can stay open for hours, and the browser sends about one request per keystroke. So its
stream and its input ask GitHub again about once a minute, not each time.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from cloud_agent.application.conversation_access import environment_access, require_allowed
from cloud_agent.application.workspace.chat_workspace import (
    NO_LIVE_HOST,
    RESTORE_STATES,
    ChatWorkspace,
    NoWorkspaceHost,
    WorkspaceNotReady,
    chat_workspace_id,
    registered_host,
    require_workspace_started,
)
from cloud_agent.application.workspace.terminal_coordination import resume_settled_terminal
from cloud_agent.application.workspace.workspace_repositories import (
    every_repository,
    require_every_repository,
)
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host
from cloud_agent.source_control.entitlement import GitHubReconnectRequired, RepoAccessUnavailable
from cloud_agent_shared.contract.call import NoFields, Unread
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    LIST_TERMINALS,
    TerminalIds,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.domain.sandbox_group import TerminalControlRoute
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.application.chat_terminals")


RECHECK_S = 60.0
#: How long a terminal goes on after the last answer while GitHub gives none.
UNANSWERED_S = 15 * 60.0
#: How long a page that shows an open terminal again waits for a check that is due.
ATTACH_WAIT_S = 3.0
_KEPT = 4096


@dataclass
class _Confirmed:
    """A chat whose owner could last work on its repositories at ``at``."""

    at: float
    asked: float
    running: asyncio.Task[None] | None = None


class TerminalAccess:
    """When each owner's access to a chat was last confirmed, in this process."""

    def __init__(self) -> None:
        #: The least recently asked first.
        self._known: dict[tuple[str, str], _Confirmed] = {}
        self._running: set[asyncio.Task[None]] = set()

    def confirm(self, user_id: str, thread_id: str) -> None:
        """Record a check that passed just now."""
        now = time.monotonic()
        self._remember((user_id, thread_id), _Confirmed(now, now))

    def knows(self, user_id: str, thread_id: str) -> bool:
        """Whether a check passed, and none was refused since."""
        return (user_id, thread_id) in self._known

    async def recheck(
        self,
        user_id: str,
        thread_id: str,
        check: Callable[[], Awaitable[Any]],
        *,
        wait_s: float = 0.0,
    ) -> None:
        """Have ``check`` run if the last one is a minute old, and raise a refusal known by then.

        The first check is waited for. A later one runs beside the terminal, which goes on: GitHub
        can take half a minute, and what refuses the access closes the terminals itself. ``wait_s``
        is for a caller that rather waits a little for the answer. A refusal is not kept, so the
        next request asks again.
        """
        key = (user_id, thread_id)
        known = self._known.get(key)
        if known is None:
            await check()
            self.confirm(user_id, thread_id)
            return
        now = time.monotonic()
        over = now - known.at >= UNANSWERED_S
        if known.running is None and (over or now - known.asked >= RECHECK_S):
            self._start(key, known, check)
        task = known.running
        if task is None:
            return
        if over or wait_s:
            await asyncio.wait({task}, timeout=None if over else wait_s)
        refusal = task.exception() if task.done() and not task.cancelled() else None
        if refusal is not None and (over or isinstance(refusal, Refused)):
            raise refusal

    def _start(
        self, key: tuple[str, str], known: _Confirmed, check: Callable[[], Awaitable[Any]]
    ) -> None:
        known.asked = time.monotonic()
        self._remember(key, known)

        async def run() -> None:
            try:
                await check()
            except Refused:
                self._known.pop(key, None)
                raise
            else:
                known.at = known.asked
            finally:
                known.running = None

        task = asyncio.create_task(run())
        known.running = task
        self._running.add(task)
        task.add_done_callback(self._ended)

    def _ended(self, task: asyncio.Task[None]) -> None:
        self._running.discard(task)
        failure = None if task.cancelled() else task.exception()
        if failure is not None and not isinstance(failure, Refused | RepoAccessUnavailable):
            logger.error("terminal_recheck_failed", exc_info=failure)

    def _remember(self, key: tuple[str, str], known: _Confirmed) -> None:
        self._known.pop(key, None)
        self._known[key] = known
        if len(self._known) > _KEPT:
            del self._known[next(iter(self._known))]


async def require_terminal_repositories(
    *,
    job: JobRow,
    user: dict[str, Any],
    store: Any,
    app_credentials: Any | None,
) -> None:
    """Refuse the chat's terminals once a repository is lost, and close those that are open.

    They stay open while GitHub cannot be asked as the owner: reconnecting gives them back.
    """
    try:
        await require_every_repository(
            job=job, user=user, store=store, app_credentials=app_credentials
        )
    except Refused as exc:
        if not isinstance(exc.__cause__, GitHubReconnectRequired):
            await _close_terminals(job, store)
        raise


async def _close_terminals(job: JobRow, store: Any) -> None:
    """Close what the host lists. The refusal stands when it does not answer."""
    workspace_id = chat_workspace_id(job)
    try:
        host = await registered_host(store, job)
        if host is None:
            return
        listed = await host.send(
            LIST_TERMINALS, NoFields(), reading=TerminalIds, workspace_id=workspace_id
        )
        for terminal in listed.terminals:
            await host.send(
                CLOSE_TERMINAL,
                NoFields(),
                reading=Unread,
                workspace_id=workspace_id,
                terminal_id=terminal.id,
            )
    except (Refused, Unavailable, SandboxManagerError) as exc:
        logger.warning(
            "terminals_left_open_after_lost_access",
            extra={
                "workspace_id": workspace_id,
                # ``HTTPException`` is what the log calls a refusal, from when the routes made it.
                "reason": type(exc).__name__
                if isinstance(exc, SandboxManagerError)
                else "HTTPException",
            },
        )


async def open_terminals(
    job: JobRow,
    user: dict[str, Any],
    *,
    store: Storage,
    app_credentials: Any | None,
    require_ready: bool = False,
    recheck_entitlement: bool = True,
    recheck_team_access: bool = True,
    access: TerminalAccess | None = None,
    reconnects: bool = False,
) -> ChatWorkspace:
    """Open the chat's workspace for a request about its terminals.

    Creating or attaching rechecks repository entitlement, which ``access`` records. Once attached,
    the stream and the input recheck it about once a minute (:class:`TerminalAccess`), so that input
    does not enumerate GitHub installations per keystroke. A page that ``reconnects`` to a terminal
    goes on as its input does while GitHub does not answer. Delete skips it so a revoked owner can
    always clean up. On a team's environment the shell holds the team's values, so every operation
    but the kill also rechecks the membership that bound them (``recheck_team_access``), and raises
    ``EnvironmentAccessRevoked`` once it ended.
    """
    if recheck_team_access and job.get("environment_binding_id"):
        require_allowed(
            await environment_access(
                store, str(user["user_id"]), str(job["environment_binding_id"])
            )
        )
    require_workspace_started(job)
    if require_ready:
        ready = job.get(
            "thread_sandbox"
        ) is not None and await store.sandbox.thread_workspace_ready(
            thread_id=str(job["thread_id"])
        )
        if not ready:
            raise WorkspaceNotReady
    if recheck_entitlement:
        owner = (str(user["user_id"]), chat_workspace_id(job))
        again = reconnects and access is not None and access.knows(*owner)
        check = partial(
            require_terminal_repositories if again else require_every_repository,
            job=job,
            user=user,
            store=store,
            app_credentials=app_credentials,
        )
        if access is not None and again:
            await access.recheck(*owner, check, wait_s=ATTACH_WAIT_S)
        else:
            await check()
            if access is not None:
                access.confirm(*owner)
    try:
        workspace = await ChatWorkspace.at_host(job, every_repository(job), store)
    except NoWorkspaceHost as exc:
        raise NoWorkspaceHost(NO_LIVE_HOST) from exc
    if job.get("terminal_resume_pending"):
        job_id = str(job["id"])
        # This job's own host, which holds the retained workspace.
        if not await resume_settled_terminal(
            workspace.id, job_id=job_id, sandbox_manager=workspace.host
        ):
            raise Unavailable(
                "workspace_unavailable", "The settled terminal workspace is still resuming."
            )
        await store.sandbox.mark_terminal_resume_complete(job_id=job_id)
        job["terminal_resume_pending"] = False
    return workspace


def attached_terminal_host(route: TerminalControlRoute) -> SandboxManagerClient | None:
    """The host an attached terminal's input, resize or kill goes to as it is.

    None of the three can start the container, so they skip the start fence and the registration.
    ``None`` sends the call the general way.
    """
    if (
        route.group_state is None
        or route.group_state in RESTORE_STATES
        or route.host_revoked
        or route.terminal_resume_pending
        or route.host is None
    ):
        return None
    return sandbox_manager_for_host(route.host)

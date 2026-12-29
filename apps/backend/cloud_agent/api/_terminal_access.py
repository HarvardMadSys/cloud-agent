"""Rechecks that the owner of an open terminal may still work on the chat's repositories.

A terminal can stay open for hours, and the browser sends about one request per keystroke. So its
stream and its input ask GitHub again about once a minute, not each time.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Request

from cloud_agent.api._workspace_access import _registered_sandbox_manager, _workspace_id
from cloud_agent.api._workspace_repositories import require_every_repository
from cloud_agent.api.services import ApiServices
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.source_control.entitlement import GitHubReconnectRequired, RepoAccessUnavailable
from cloud_agent.workers.process_services import services_of

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.domain.execution import JobRow

logger = get_logger(__name__)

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
        check: Callable[[], Awaitable[None]],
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
        if refusal is not None and (over or isinstance(refusal, HTTPException)):
            raise refusal

    def _start(
        self, key: tuple[str, str], known: _Confirmed, check: Callable[[], Awaitable[None]]
    ) -> None:
        known.asked = time.monotonic()
        self._remember(key, known)

        async def run() -> None:
            try:
                await check()
            except HTTPException:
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
        if failure is not None and not isinstance(failure, HTTPException | RepoAccessUnavailable):
            logger.error("terminal_recheck_failed", exc_info=failure)

    def _remember(self, key: tuple[str, str], known: _Confirmed) -> None:
        self._known.pop(key, None)
        self._known[key] = known
        if len(self._known) > _KEPT:
            del self._known[next(iter(self._known))]


def terminal_access(request: Request) -> TerminalAccess:
    """What this server remembers of the access behind its open terminals."""
    return services_of(request.app, ApiServices).terminal_access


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
    except HTTPException as exc:
        if not isinstance(exc.__cause__, GitHubReconnectRequired):
            await _close_terminals(job, store)
        raise


async def _close_terminals(job: JobRow, store: Any) -> None:
    """Close what the host lists. The refusal stands when it does not answer."""
    workspace_id = _workspace_id(job)
    try:
        host = await _registered_sandbox_manager(store, job)
        if host is None:
            return
        listed = await host.list_terminals(workspace_id)
        for terminal in listed.get("terminals") or []:
            await host.delete_terminal(workspace_id, str(terminal["id"]))
    except (HTTPException, SandboxManagerError) as exc:
        logger.warning(
            "terminals_left_open_after_lost_access",
            extra={"workspace_id": workspace_id, "reason": type(exc).__name__},
        )

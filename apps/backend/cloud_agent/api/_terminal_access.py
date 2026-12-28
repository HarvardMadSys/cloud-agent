"""Rechecks that the owner of an open terminal may still work on the chat's repositories.

A terminal can stay open for hours, and the browser sends about one request per keystroke. So its
stream and its input ask GitHub again about once a minute, not each time.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Request

from cloud_agent.api._workspace_access import _registered_sandbox_manager, _workspace_id
from cloud_agent.api._workspace_repositories import require_every_repository
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.source_control.entitlement import GitHubReconnectRequired, RepoAccessUnavailable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.domain.execution import JobRow

logger = get_logger(__name__)

RECHECK_S = 60.0
#: How long a terminal goes on after the last answer while GitHub gives none.
UNANSWERED_S = 15 * 60.0
_KEPT = 4096


class TerminalAccess:
    """When each owner's access to a chat was last confirmed, in this process."""

    def __init__(self) -> None:
        #: When it was confirmed and when it was last asked, the least recently asked first.
        self._known: dict[tuple[str, str], tuple[float, float]] = {}

    async def recheck(
        self, user_id: str, thread_id: str, check: Callable[[], Awaitable[None]]
    ) -> None:
        """Run ``check`` if the last one is a minute old, and raise its refusal.

        While one runs, the requests of a terminal that was confirmed before go on. A refusal is
        not kept, so the next request asks again.
        """
        key = (user_id, thread_id)
        now = time.monotonic()
        confirmed, asked = self._known.pop(key, (None, now))
        if confirmed is not None:
            if now - asked < RECHECK_S:
                self._known[key] = (confirmed, asked)
                return
            self._remember(key, confirmed, now)
        try:
            await check()
        except RepoAccessUnavailable:
            if confirmed is None or now - confirmed >= UNANSWERED_S:
                self._known.pop(key, None)
                raise
        except BaseException:
            self._known.pop(key, None)
            raise
        else:
            self._remember(key, now, now)

    def _remember(self, key: tuple[str, str], confirmed: float, asked: float) -> None:
        self._known.pop(key, None)
        self._known[key] = (confirmed, asked)
        if len(self._known) > _KEPT:
            del self._known[next(iter(self._known))]


def terminal_access(request: Request) -> TerminalAccess:
    """What this server remembers of the access behind its open terminals."""
    state = request.app.state
    if not hasattr(state, "terminal_access"):
        state.terminal_access = TerminalAccess()
    return state.terminal_access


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

"""Owner authentication and authorization for the agent surface."""

from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING

from fastapi import Depends, Header, HTTPException, Request

from cloud_agent.accounts.directory import access_of
from cloud_agent.accounts.session_cookie import local_session_from_cookies
from cloud_agent.api.deps import (
    app_owner_directory,
    bearer_token,
    get_current_user,
    get_owner_directory,
    get_storage,
    local_session_owner,
    looks_like_agent_token,
    require_agent_access,
    require_permission,
    resolve_agent_access,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.conversation_refusals import JobNotFound
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from typing import Any

    from cloud_agent.accounts.directory import LocalOwnerDirectory
    from cloud_agent.domain.agent_access import AgentAccess
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.storage.assembly import Storage


#: The longest one owner SSE response stays open; its client then resumes, admitted again.
OWNER_STREAM_MAX_S = 15 * 60.0

OWNER_STREAM_END_SPREAD = 0.15


def owner_stream_closes_at(
    opened_at: float, cap: float, *, draw: Callable[[], float] = random.random
) -> float:
    """A random point in the last 15% of ``cap``, so streams opened together do not end together."""
    return opened_at + cap * (1.0 - OWNER_STREAM_END_SPREAD * draw())


#: How often an open owner stream re-reads its session and admission, which bounds how
#: long a revoked or suspended account's stream lives.
LOCAL_STREAM_RECHECK_S = 30.0


def owner_stream_guard(
    request: Request,
    user_id: str,
    still_allowed: Callable[[], Awaitable[bool]] | None = None,
) -> Callable[[], Awaitable[bool]]:
    """A check an owner stream calls between frames; ``False`` ends it. Fails closed.

    ``still_allowed`` is what else this stream depends on, asked after the owner's admission.
    """
    checked = time.monotonic()

    async def admitted() -> bool:
        nonlocal checked
        if time.monotonic() - checked < LOCAL_STREAM_RECHECK_S:
            return True
        checked = time.monotonic()
        request.state.local_session = None
        try:
            owner = await local_session_owner(request, request.headers.get("authorization"))
            if owner is None or owner.account.id != user_id:
                return False
            decision = await resolve_agent_access(app_owner_directory(request), user_id)
        except HTTPException:
            return False
        if not decision.permits("agent.use"):
            return False
        return still_allowed is None or await still_allowed()

    return admitted


async def authenticate_agent_owner(
    request: Request,
    authorization: str | None = Header(None),
    storage: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Authenticate an Agent owner from their account session, by cookie or bearer.

    A worker token (``ajt.*``) with no cookie is a 403, to tell an escaped one from
    a missing session.
    """
    presented = bearer_token(authorization)
    cookie = local_session_from_cookies(request.cookies)
    if not cookie and looks_like_agent_token(presented):
        raise typed_error(
            403, "insufficient_scope", "This credential is a runner's, not an owner's."
        )

    return await get_current_user(request=request, authorization=authorization, storage=storage)


def _access_in_session(request: Request, user_id: str) -> AgentAccess | None:
    """The permissions in the account record the session read brought, if it is ``user_id``'s."""
    kept = getattr(request.state, "local_session", None)
    owner = kept[1] if kept is not None else None
    if owner is None or owner.account.id != user_id:
        return None
    return access_of(owner.account)


async def require_agent_owner(
    request: Request,
    user: dict[str, Any] = Depends(authenticate_agent_owner),
    owners: LocalOwnerDirectory = Depends(get_owner_directory),
) -> dict[str, Any]:
    """Require the account's current ``agent.use`` for every owner read and write.

    The session was read with its whole account just before this, so that record decides and the
    account is not read twice.
    """
    decision = _access_in_session(request, user["user_id"])
    if decision is None:
        decision = await require_agent_access(owners, user["user_id"])
    else:
        require_permission(decision)
    return {**user, "agent_access": decision.model_dump()}


async def _owned_job(
    store: Storage,
    job_id: str,
    user: dict[str, Any],
) -> JobRow:
    """A job the caller owns, or a 404, so ids cannot be probed across accounts."""
    job = await store.conversation_queries.get_job(job_id)
    if job is None or job["user_id"] != user["user_id"] or job.get("deleted_at") is not None:
        raise JobNotFound(job_id)
    log_context.add(job_id=job_id, thread_id=job.get("thread_id"))
    return job


async def _require_owned_job(
    store: Storage,
    job_id: str,
    user: dict[str, Any],
) -> None:
    """Refuse a job that is not the caller's, without reading it whole."""
    if not await store.conversation_queries.owns_job(job_id=job_id, user_id=user["user_id"]):
        raise JobNotFound(job_id)
    log_context.add(job_id=job_id)

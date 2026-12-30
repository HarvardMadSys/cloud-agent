"""The signed-in browser's session: who it is, and signing it out.

A session whose access was revoked stays identifiable with a denied decision, so the app
can explain the refusal without a sign-in loop. 401 means "not signed in"; 503 that it
cannot be told just now.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api.deps import (
    get_current_user,
    get_owner_directory,
    get_storage,
    resolve_agent_access,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.session import SessionUserResponse

logger = get_logger(__name__)

router = APIRouter(prefix="/v1/session", dependencies=[Depends(never_cached)])


@router.post("/logout")
async def session_logout(request: Request, response: Response) -> dict[str, bool]:
    """End the browser's active session, then clear the cookie with its last account.

    Unauthenticated, so an expired session can sign out. The server-side row is revoked
    first; a store that cannot revoke it answers 503. A tab left on another account
    is refused with 409, so it does not end the session of the one now active.
    """
    await _end_local_session(request, response)
    return {"ok": True}


async def _end_local_session(request: Request, response: Response) -> None:
    """Sign the browser's active account out; the cookie goes with its last account."""
    from cloud_agent.accounts.session_cookie import (
        expire_local_session_cookies,
        presented_local_token,
    )
    from cloud_agent.accounts.tokens import looks_like_session_token
    from cloud_agent.api._local_browser import current_browser, sign_out_of_browser
    from cloud_agent.api.deps import bearer_token, refuse_switched_account

    token = presented_local_token(
        request.cookies, bearer_token(request.headers.get("authorization"))
    )
    if not looks_like_session_token(token):
        expire_local_session_cookies(response)
        return
    try:
        browser = await current_browser(request)
        if browser is not None:
            if browser.active_account_id is not None:
                refuse_switched_account(request, browser)
                await sign_out_of_browser(request, response, browser, browser.active_account_id)
            return
    except HTTPException:
        raise
    except Exception:
        logger.warning(
            "agent_local_sign_out_failed",
            exc_info=True,
            extra={"event": "agent_local_sign_out_failed"},
        )
        raise HTTPException(
            status_code=503, detail="Could not end the session; try again shortly."
        ) from None
    expire_local_session_cookies(response)


async def _local_me(
    request: Request, owners: Any, user_id: str, storage: Any = None
) -> SessionUserResponse:
    """The account, its current access and its application, all read just now."""
    from cloud_agent.api._local_auth import local_session_user
    from cloud_agent.api.deps import local_session_owner

    owner = await local_session_owner(request, request.headers.get("authorization"), storage)
    if owner is None or owner.account.id != user_id:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    decision = await resolve_agent_access(owners, user_id)
    return local_session_user(owner.account, decision)


@router.get("/me", response_model=SessionUserResponse, response_model_exclude_none=True)
async def session_me(
    request: Request,
    owners: Any = Depends(get_owner_directory),
    storage: Any = Depends(get_storage),
) -> SessionUserResponse:
    """Return session identity and a fresh Agent access decision."""
    user = await get_current_user(
        request=request, authorization=request.headers.get("authorization"), storage=storage
    )
    return await _local_me(request, owners, user["user_id"], storage)


@router.post(
    "/file-save-access",
    status_code=204,
    include_in_schema=False,
    dependencies=[Depends(require_agent_owner)],
)
async def may_save_files() -> None:
    """Confirm an owner, for the edge, before it takes the body of a file save."""

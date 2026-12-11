"""Owners' own vendor sign-ins kept across their chats: the host's copy and the owner's list.

A host sends the login file of a chat whose sign-in changed at the end of a
turn (``POST /v1/agent/worker/jobs/{job_id}/subscription-login``). It is part
of the worker surface (:mod:`cloud_agent.api.worker`) and fenced the same
way: only the attempt holding the job's live lease is heard, and an attempt
that lost it is answered 409. A copy another chat's change got ahead of is
answered ``kept: false``, never 409, which a host takes for a lost lease.

An owner lists the agents whose sign-in is kept for them, and forgets one
(``/v1/agent/subscription-logins``). Neither answers the file itself: no
route does. See :mod:`cloud_agent_shared.kept_logins` for the protocol.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute, validation_answer
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.worker import _lease_lost, _match_job, _worker_claims
from cloud_agent.application.kept_logins import keep_chat_login, owner_kept_logins
from cloud_agent_shared.kept_logins import DIGEST_PATTERN, KEPT_LOGIN_MAX_CHARS, keepable_vendor

if TYPE_CHECKING:
    from fastapi.responses import JSONResponse

    from cloud_agent.ports.subscription_logins import SubscriptionLoginRepository


class _Storage(Protocol):
    subscription_logins: SubscriptionLoginRepository


class _WorkerKeptLoginRoute(HostBodyLimitRoute, SensitiveRoute):
    """A host's bounded body; a refusal says where and why, never what was sent."""

    def validation_response(self, exc: Exception) -> JSONResponse:
        """The input-free 422."""
        assert isinstance(exc, RequestValidationError)
        return validation_answer(exc.errors())


class _OwnerRoute(SensitiveRoute):
    """``no-store`` on every answer, and an input-free 422."""

    def validation_response(self, exc: Exception) -> JSONResponse:
        """The input-free 422."""
        assert isinstance(exc, RequestValidationError)
        return validation_answer(exc.errors())


worker_router = APIRouter(prefix="/v1/agent", route_class=_WorkerKeptLoginRoute)
router = APIRouter(
    prefix="/v1/agent/subscription-logins", tags=["subscription-logins"], route_class=_OwnerRoute
)


class WorkerKeepLoginRequest(BaseModel):
    """A chat's login file, which changed since the chat last took or gave one."""

    model_config = ConfigDict(extra="forbid")

    #: The agent whose subscription the job runs on.
    runtime: str = Field(..., pattern=r"^[a-z][a-z0-9-]{0,31}$")
    #: The login file in base64: the owner's credential.
    content: str = Field(..., min_length=1, max_length=KEPT_LOGIN_MAX_CHARS, repr=False)
    #: The SHA-256 of the file this chat last took or gave; ``None`` when it holds none.
    base_digest: str | None = Field(None, pattern=DIGEST_PATTERN)


class WorkerKeepLoginResponse(BaseModel):
    """Whether the host marks the chat's login with the copy's digest.

    ``true`` when the copy is now the owner's kept sign-in, or was before and
    has since been replaced or forgotten: the chat's next start then restores
    the kept one, or drops it. ``false`` when another chat's copy came first.
    """

    kept: bool


class KeptSignIn(BaseModel):
    """One agent whose sign-in is kept for the owner; never the sign-in itself."""

    runtime: str
    agent: str
    account: str
    kept_at: datetime


class KeptSignInList(BaseModel):
    """The owner's kept sign-ins, in runtime order."""

    kept: list[KeptSignIn]


@worker_router.post(
    "/worker/jobs/{job_id}/subscription-login", response_model=WorkerKeepLoginResponse
)
async def worker_keep_login(
    job_id: str,
    body: WorkerKeepLoginRequest,
    authorization: str | None = Header(None),
    store: _Storage | None = Depends(get_storage),
) -> WorkerKeepLoginResponse:
    """Keep a chat's changed login for its owner, unless another chat's change came first.

    ``kept: false`` too while the deployment does not keep that agent's
    sign-in or cannot encrypt it: the chat keeps its own, as before.
    """
    storage = require_store(store)
    claims = _worker_claims(authorization)
    _match_job(claims, job_id)
    try:
        outcome = await keep_chat_login(
            storage,
            job_id=job_id,
            attempt_id=claims["attempt_id"],
            lease_generation=claims["lease_generation"],
            runtime=body.runtime,
            content=body.content,
            base_digest=body.base_digest,
        )
    except ValueError as exc:
        raise typed_error(422, "kept_login_invalid", str(exc)) from None
    if outcome == "lease_lost":
        raise _lease_lost()
    if outcome == "not_subscription":
        raise typed_error(
            422,
            "kept_login_not_subscription",
            "This job does not run on that agent's subscription.",
        )
    return WorkerKeepLoginResponse(kept=outcome == "kept")


@router.get("", response_model=KeptSignInList)
async def list_kept_sign_ins(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> KeptSignInList:
    """The agents whose sign-in this deployment keeps for the owner, and since when."""
    kept = await owner_kept_logins(require_store(store), user_id=user["user_id"])
    return KeptSignInList(kept=[KeptSignIn(**item) for item in kept])


@router.delete("/{runtime}", status_code=204)
async def forget_kept_sign_in(
    runtime: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> Response:
    """Forget the owner's kept sign-in to ``runtime``.

    The owner's chats stop starting with it: each one still holding it drops
    it when its agent next starts, and signs in again on its own.
    """
    if keepable_vendor(runtime) is None:
        raise HTTPException(status_code=404, detail="No sign-in of this agent is kept.")
    forgotten = await require_store(store).subscription_logins.forget_login(
        user_id=user["user_id"], runtime=runtime
    )
    if not forgotten:
        raise HTTPException(status_code=404, detail="No sign-in of this agent is kept.")
    return Response(status_code=204)


__all__ = [
    "KeptSignIn",
    "KeptSignInList",
    "WorkerKeepLoginRequest",
    "WorkerKeepLoginResponse",
    "router",
    "worker_router",
]

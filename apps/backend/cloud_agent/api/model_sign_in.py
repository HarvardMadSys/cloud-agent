"""Owner routes for signing in at the deployment's model provider for a key.

The flow, and what is checked before a key is requested, is ``application.model_sign_in``.
The code, the state, the handle and the key are never answered or logged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._local_auth import local_accounts
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._progress_answer import answer_with_progress
from cloud_agent.api.deps import get_client_ip, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.model_connections import (
    _VERIFY_RESPONSES,
    ModelConnectionView,
    _ConnectionRoute,
    _view,
    verification_failed,
)
from cloud_agent.application.model_account_link import OwnerLink, shared_provider
from cloud_agent.application.model_connection_save import (
    CheckLimitReached,
    VerificationRefused,
    VerificationTimedOut,
)
from cloud_agent.application.model_sign_in import (
    SignInLimitReached,
    SignInStorage,
    create_account,
    finish_sign_in,
    sign_in_provider,
    start_sign_in,
)

if TYPE_CHECKING:
    from cloud_agent.application.model_connection_check import ReportProgress

router = APIRouter(
    prefix="/v1/agent/model-sign-in", tags=["model-connections"], route_class=_ConnectionRoute
)


class ModelSignInStart(BaseModel):
    """Where to send the browser: the provider's page, with this owner's challenge."""

    authorization_url: str


class ModelSignInFinish(BaseModel):
    """What the provider sent back to the web app's callback page."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1, max_length=2048, repr=False)
    state: str = Field(..., min_length=1, max_length=512, repr=False)


class ModelSignInSaved(BaseModel):
    """The connection the sign-in saved, and the configured models it left off."""

    connection: ModelConnectionView
    #: Already on another of the owner's connections, or usable by no agent with this key.
    skipped_models: list[str]


#: For the two routes that set the models up (``answer_with_progress``).
_SET_UP_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": (
            "The progress and then the answer, for a client that accepts `text/event-stream`. "
            'A `progress` event is `{"stage": "key"}` while the provider is asked for the key, '
            'then `{"stage": "models", "models": [{"model", "state"}], "saved": [...]}` at each '
            "change, with the state `waiting`, `checking` or `checked`. The connection is there "
            "from the first model in `saved` on. One `answer` event ends it, with the `status` "
            "and `body` of the plain answer."
        ),
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
    },
    **_VERIFY_RESPONSES,
}


@router.post(
    "",
    response_model=ModelSignInStart,
    responses={429: {"description": "The owner started too many sign-ins in the last hour."}},
)
async def start_model_sign_in(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: SignInStorage | None = Depends(get_storage),
) -> ModelSignInStart:
    """Start signing in at the provider; nothing is saved until it sends the owner back."""
    try:
        url = await start_sign_in(require_store(store), user_id=user["user_id"])
    except SignInLimitReached:
        raise typed_error(
            429,
            "model_sign_in_rate_limited",
            "You started signing in too many times in the last hour. "
            "Try again later, or add the connection by hand.",
            **{"Retry-After": "3600"},
        ) from None
    return ModelSignInStart(authorization_url=url)


def _provider_name() -> str:
    provider = sign_in_provider()
    return provider.name if provider is not None else "The provider"


@router.post(
    "/finish", response_model=ModelSignInSaved, status_code=201, responses=_SET_UP_RESPONSES
)
async def finish_model_sign_in(
    body: ModelSignInFinish,
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: SignInStorage | None = Depends(get_storage),
) -> ModelSignInSaved | Response:
    """Exchange the provider's code for the owner's key and save the verified connection."""
    live = require_store(store)
    return await answer_with_progress(
        request, lambda report: _finished(live, user["user_id"], body, report), status_code=201
    )


async def _finished(
    store: SignInStorage, user_id: str, body: ModelSignInFinish, report: ReportProgress | None
) -> ModelSignInSaved:
    try:
        saved = await finish_sign_in(
            store, user_id=user_id, code=body.code, state=body.state, report=report
        )
    except CheckLimitReached:
        raise typed_error(
            429,
            "model_connection_check_limit",
            "Too many verifications in the last hour, so no key was requested. Try again later.",
        ) from None
    except VerificationTimedOut:
        raise typed_error(
            504,
            "model_connection_verification_timeout",
            f"{_provider_name()} issued a key, but verifying it took too long. Nothing was "
            "saved here; the key can be deleted at the provider.",
        ) from None
    except VerificationRefused as refused:
        raise verification_failed(
            f"{_provider_name()} issued a key, but no model could be verified "
            "for any agent with it. Nothing was saved here; the key can be deleted at "
            "the provider.",
            refused,
        ) from None
    return ModelSignInSaved(connection=_view(saved.row), skipped_models=saved.skipped)


@router.post(
    "/account",
    response_model=ModelSignInSaved,
    status_code=201,
    responses={
        **_SET_UP_RESPONSES,
        409: {"description": "Already connected, or a setup of the owner's is still running."},
    },
)
async def create_model_account(
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: SignInStorage | None = Depends(get_storage),
) -> ModelSignInSaved | Response:
    """Have the provider make the owner's account there, and save the verified connection."""
    live = require_store(store)
    link = _owner_link(request, user["user_id"])
    return await answer_with_progress(
        request, lambda report: _account_made(live, user["user_id"], report, link), status_code=201
    )


def _owner_link(request: Request, account_id: str) -> OwnerLink | None:
    """The owner's link to the provider, where it is also the one people sign in with."""
    provider = shared_provider()
    if provider is None:
        return None
    accounts = local_accounts(request)

    async def linked() -> None:
        await accounts.record_account_audit(
            action="agent.local_account.link_provider",
            actor_id=f"self:{account_id}",
            admin_ip=get_client_ip(request),
            account_id=account_id,
            details={"provider": provider.identity.name, "by": "model_setup"},
        )

    return OwnerLink(accounts, provider.identity, account_id, linked)


async def _account_made(
    store: SignInStorage,
    user_id: str,
    report: ReportProgress | None,
    link: OwnerLink | None,
) -> ModelSignInSaved:
    try:
        saved = await create_account(store, user_id=user_id, report=report, link=link)
    except CheckLimitReached:
        raise typed_error(
            429,
            "model_connection_check_limit",
            "Too many verifications in the last hour, so nothing was set up. Try again later.",
        ) from None
    except VerificationTimedOut:
        raise typed_error(
            504,
            "model_connection_verification_timeout",
            "Verifying your models took too long, so nothing was saved. Try again later.",
        ) from None
    except VerificationRefused as refused:
        raise verification_failed(
            "No model could be verified for any agent, so nothing was saved. Try again later.",
            refused,
        ) from None
    return ModelSignInSaved(connection=_view(saved.row), skipped_models=saved.skipped)

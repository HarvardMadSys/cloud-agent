"""Owner routes for signing in at the deployment's model provider for a key.

The flow, and what is checked before a key is requested, is ``application.model_sign_in``.
The code, the state, the handle and the key are never answered or logged.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import error_detail, typed_error
from cloud_agent.api.model_connections import (
    _VERIFY_RESPONSES,
    ModelConnectionView,
    ModelStatusView,
    _ConnectionRoute,
    _view,
)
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
    "/finish", response_model=ModelSignInSaved, status_code=201, responses=_VERIFY_RESPONSES
)
async def finish_model_sign_in(
    body: ModelSignInFinish,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: SignInStorage | None = Depends(get_storage),
) -> ModelSignInSaved:
    """Exchange the provider's code for the owner's key and save the verified connection."""
    try:
        saved = await finish_sign_in(
            require_store(store), user_id=user["user_id"], code=body.code, state=body.state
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
        raise HTTPException(
            422,
            error_detail(
                "model_connection_verification_failed",
                f"{_provider_name()} issued a key, but no model could be verified "
                "for any agent with it. Nothing was saved here; the key can be deleted at "
                "the provider.",
                models=[ModelStatusView(**status).model_dump() for status in refused.statuses],
            ),
        ) from None
    return ModelSignInSaved(connection=_view(saved.row), skipped_models=saved.skipped)


@router.post(
    "/account",
    response_model=ModelSignInSaved,
    status_code=201,
    responses={
        **_VERIFY_RESPONSES,
        409: {"description": "Already connected, or a setup of the owner's is still running."},
    },
)
async def create_model_account(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: SignInStorage | None = Depends(get_storage),
) -> ModelSignInSaved:
    """Have the provider make the owner's account there, and save the verified connection."""
    try:
        saved = await create_account(require_store(store), user_id=user["user_id"])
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
        raise HTTPException(
            422,
            error_detail(
                "model_connection_verification_failed",
                "No model could be verified for any agent, so nothing was saved. Try again later.",
                models=[ModelStatusView(**status).model_dump() for status in refused.statuses],
            ),
        ) from None
    return ModelSignInSaved(connection=_view(saved.row), skipped_models=saved.skipped)

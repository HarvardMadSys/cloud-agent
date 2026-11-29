"""The owner route that rewrites a draft before it is sent.

``POST /v1/agent/prompts/rewrite`` asks the model the composer has selected
for clarification questions or a complete prompt
(``application.prompt_rewrite``). It creates no job and stores nothing. The
draft is sensitive input: a validation failure answers which field was wrong
without echoing it, and every answer is ``no-store``.

A rewrite on a connection the deployment provides spends the deployment's
key, so what it used is added to the owner's use of that connection here, at
the model's listed prices, as the model relay records a turn's request
(``api.model_relay``). A record that could not be written is logged with its
amount; the rewrite is still answered.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from cloud_agent.api._model_relay_charges import Charge, report, write_charge
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.application.prompt_rewrite import (
    PromptRewriteError,
    RewriteLimiter,
    RewriteUse,
    rewrite_prompt,
)
from cloud_agent.domain.operator_models import request_cost
from cloud_agent.schemas.prompt_rewrite import (
    PromptRewritePrompt,
    PromptRewriteQuestions,
    PromptRewriteRequest,
    PromptRewriteResponse,
)

if TYPE_CHECKING:
    from cloud_agent.ports import ModelConnectionRepository, OperatorModelRepository


class _RewriteRoute(SensitiveRoute):
    """Answer which field was invalid, never the draft that was sent."""

    def validation_response(self, exc: Exception) -> JSONResponse:
        errors = exc.errors() if isinstance(exc, RequestValidationError) else []
        fields = [".".join(str(part) for part in error.get("loc", ())[1:]) for error in errors[:10]]
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "error": {
                        "type": "invalid_rewrite_request",
                        "message": "Check the draft, the model and the answers.",
                        "fields": fields,
                    }
                }
            },
        )


router = APIRouter(prefix="/v1/agent", tags=["prompts"], route_class=_RewriteRoute)

#: This process's rewrites in flight and in the last hour, per owner. A test
#: replaces it through :func:`get_rewrite_limiter`.
_LIMITER = RewriteLimiter()


def get_rewrite_limiter() -> RewriteLimiter:
    """Dependency: the process's rewrite limiter."""
    return _LIMITER


class _Storage(Protocol):
    model_connections: ModelConnectionRepository
    operator_models: OperatorModelRepository


async def _record(store: _Storage, use: RewriteUse) -> None:
    """Add a provided-model rewrite to its owner's use today, at the model's prices."""
    charge = Charge(
        connection_id=use.connection_id,
        user_id=use.user_id,
        model=use.model,
        day=datetime.now(UTC).date(),
        cost_microusd=0,
        used=use.used,
        estimated=use.estimated,
    )
    try:
        listed = await store.operator_models.operator_prices(connection_ids=[use.connection_id])
        prices = listed.get(use.connection_id, {}).get(use.model)
        if prices is not None:
            charge = replace(charge, cost_microusd=request_cost(prices, use.used))
        await write_charge(store, charge)
    except Exception:
        # The rewrite was served. Its record is reported, not allowed to fail it.
        report("agent_prompt_rewrite_charge_lost", charge, error=True)
        return
    report("agent_prompt_rewrite_charged", charge)


@router.post(
    "/prompts/rewrite",
    response_model=PromptRewriteResponse,
    responses={
        409: {"description": "The model cannot be used, or a rewrite is already running."},
        429: {"description": "The owner's hourly rewrites, or the provider's limit, were reached."},
        502: {"description": "The provider failed, or the model's answer was not a rewrite."},
        503: {"description": "Rewriting is unavailable."},
    },
)
async def rewrite_agent_prompt(
    body: PromptRewriteRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
    limiter: RewriteLimiter = Depends(get_rewrite_limiter),
) -> PromptRewriteQuestions | PromptRewritePrompt:
    """Ask clarification questions about a draft, or rewrite it, with the selected model."""
    storage = require_store(store)

    async def record(use: RewriteUse) -> None:
        await _record(storage, use)

    try:
        return await rewrite_prompt(
            body, user_id=user["user_id"], store=storage, limiter=limiter, record=record
        )
    except PromptRewriteError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error": {"type": exc.error_type, "message": str(exc)}},
        ) from None


__all__ = ["get_rewrite_limiter", "router"]

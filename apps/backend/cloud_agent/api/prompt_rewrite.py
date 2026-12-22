"""The owner route that rewrites a draft before it is sent.

It creates no job and stores nothing. A validation failure never echoes the draft. A rewrite on
a provided connection adds what it used to the owner's use of it, as the model relay does.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError

from cloud_agent.api._model_relay_charges import Charge, report, write_charge
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute, encodable_json_response
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import error_detail, typed_error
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
    from collections.abc import Coroutine

    from fastapi.responses import JSONResponse

    from cloud_agent.ports import ModelConnectionRepository, OperatorModelRepository


class _RewriteRoute(SensitiveRoute):
    """Answer which field was invalid, never the draft that was sent."""

    def validation_response(self, exc: Exception) -> JSONResponse:
        errors = exc.errors() if isinstance(exc, RequestValidationError) else []
        fields = [".".join(str(part) for part in error.get("loc", ())[1:]) for error in errors[:10]]
        return encodable_json_response(
            {
                "detail": error_detail(
                    "invalid_rewrite_request",
                    "Check the draft, the model and the answers.",
                    fields=fields,
                )
            },
            status_code=422,
        )


router = APIRouter(prefix="/v1/agent", tags=["prompts"], route_class=_RewriteRoute)

#: A test replaces it through :func:`get_rewrite_limiter`.
_LIMITER = RewriteLimiter()


def get_rewrite_limiter() -> RewriteLimiter:
    """Dependency: the process's rewrite limiter."""
    return _LIMITER


_Result = PromptRewriteQuestions | PromptRewritePrompt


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
        # The rewrite was served: its record is reported, not allowed to fail it.
        report("agent_prompt_rewrite_charge_lost", charge, error=True)
        return
    report("agent_prompt_rewrite_charged", charge)


#: Answered to a caller that has gone, for the access log.
_CALLER_LEFT = 499


async def _left(request: Request) -> None:
    """Return once the caller's connection has closed."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _unless_left(request: Request, rewriting: Coroutine[Any, Any, _Result]) -> _Result | None:
    """What ``rewriting`` answers, or ``None`` once the caller has left.

    Cancelling it closes the provider's connection; its cleanup, the use record included, has
    finished when this returns.
    """
    answer = asyncio.ensure_future(rewriting)
    left = asyncio.ensure_future(_left(request))
    try:
        await asyncio.wait({answer, left}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        left.cancel()
        if not answer.done():
            answer.cancel()
        await asyncio.wait({answer, left})
    return None if answer.cancelled() else answer.result()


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
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
    limiter: RewriteLimiter = Depends(get_rewrite_limiter),
) -> PromptRewriteQuestions | PromptRewritePrompt | Response:
    """Ask clarification questions about a draft, or rewrite it, with the selected model."""
    storage = require_store(store)

    async def record(use: RewriteUse) -> None:
        await _record(storage, use)

    try:
        result = await _unless_left(
            request,
            rewrite_prompt(
                body, user_id=user["user_id"], store=storage, limiter=limiter, record=record
            ),
        )
    except PromptRewriteError as exc:
        raise typed_error(exc.status_code, exc.error_type, str(exc)) from None
    return Response(status_code=_CALLER_LEFT) if result is None else result

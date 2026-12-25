"""The runner's event uploads, in batches, fenced like :mod:`cloud_agent.api.worker`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Header, Response

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.worker import _lease_lost, _worker_claims
from cloud_agent.schemas.events import (
    WorkerEventBatchRequest,
    WorkerEventBatchResponse,
    WorkerEventRequest,
)
from cloud_agent.task_titles import agent_title
from cloud_agent_shared.event_payloads import SESSION_TITLE
from cloud_agent_shared.subscription_models import MODELS_LISTED, listed_models
from cloud_agent_shared.subscription_snapshots import RATE_LIMIT_PHASE
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

if TYPE_CHECKING:
    from cloud_agent.ports import (
        AttemptCommands,
        ConversationCommands,
        SubscriptionLoginRepository,
        SubscriptionModelRepository,
    )
    from cloud_agent.ports.environments import EnvironmentWorkspaceRepository

router = APIRouter(prefix="/v1/agent", route_class=HostBodyLimitRoute)


class _EventStorage(Protocol):
    """The capabilities an event upload reaches the store for."""

    attempt_commands: AttemptCommands
    conversation_commands: ConversationCommands
    subscription_logins: SubscriptionLoginRepository
    subscription_models: SubscriptionModelRepository

    @property
    def environments(self) -> EnvironmentWorkspaceRepository:
        """Where an environment's preparation receipt is recorded."""
        ...


@router.post("/worker/jobs/{job_id}/questions:changed", status_code=204)
async def worker_notify_question_change(
    job_id: str,
    authorization: str | None = Header(None),
    store: _EventStorage | None = Depends(get_storage),
) -> Response:
    """Wake owner question readers for this attempt's exact conversation."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    notified = await job_store.attempt_commands.notify_question_change(
        job_id=job_id,
        **claims,
    )
    if not notified:
        raise _lease_lost()
    return Response(status_code=204)


@router.post(
    "/worker/jobs/{job_id}/events:batch",
    response_model=WorkerEventBatchResponse,
    status_code=201,
)
async def worker_append_events(
    job_id: str,
    body: WorkerEventBatchRequest,
    authorization: str | None = Header(None),
    store: _EventStorage | None = Depends(get_storage),
) -> WorkerEventBatchResponse:
    """Append events, oldest first, in one fenced transaction.

    A replayed ``event_seq`` succeeds. The answer says whether the owner asked to stop.
    """
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    appended = await job_store.attempt_commands.append_events(
        **claims,
        events=[(event.event_type, event.payload, event.event_seq) for event in body.events],
    )
    if appended is None:
        raise _lease_lost()
    # After the commit: the receipt has its own fenced transaction, which locks the job.
    for event in body.events:
        await _record_environment_preparation(job_store, job_id, claims, event)
        await _record_listed_models(job_store, job_id, claims, event)
        await _record_session_title(job_store, job_id, claims, event)
        await _record_rate_limit_snapshot(job_store, job_id, claims, event)
    return WorkerEventBatchResponse(cancel_requested=appended.cancel_requested)


async def _record_environment_preparation(
    job_store: _EventStorage, job_id: str, claims: dict[str, Any], event: WorkerEventRequest
) -> None:
    if (
        event.event_type == "lifecycle"
        and event.payload
        and event.payload.get("phase") == "environment_prepared"
    ):
        await job_store.environments.record_worker_environment_preparation(
            job_id, claims["attempt_id"], claims["lease_generation"], event.payload
        )


async def _record_listed_models(
    job_store: _EventStorage, job_id: str, claims: dict[str, Any], event: WorkerEventRequest
) -> None:
    payload = event.payload
    if event.event_type != "lifecycle" or not payload or payload.get("phase") != MODELS_LISTED:
        return
    runtime = payload.get("runtime")
    reported = payload.get("models")
    if runtime not in SUBSCRIPTION_VENDORS or not isinstance(reported, list):
        return
    models = listed_models(reported)
    if models:
        await job_store.subscription_models.record_listed_models(
            job_id=job_id,
            **claims,
            runtime=str(runtime),
            models=models,
        )


async def _record_session_title(
    job_store: _EventStorage, job_id: str, claims: dict[str, Any], event: WorkerEventRequest
) -> None:
    payload = event.payload
    if event.event_type != "lifecycle" or not payload or payload.get("phase") != SESSION_TITLE:
        return
    title = agent_title(payload.get("title"))
    if title is not None:
        await job_store.conversation_commands.adopt_agent_title(
            job_id=job_id,
            **claims,
            title=title,
        )


async def _record_rate_limit_snapshot(
    job_store: _EventStorage, job_id: str, claims: dict[str, Any], event: WorkerEventRequest
) -> None:
    payload = event.payload
    if event.event_type != "lifecycle" or not payload or payload.get("phase") != RATE_LIMIT_PHASE:
        return
    info = payload.get("info")
    if not isinstance(info, dict):
        return
    await job_store.subscription_logins.record_job_rate_limit(
        job_id=job_id,
        **claims,
        info=info,
    )

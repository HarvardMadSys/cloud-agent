"""The runner's event uploads, in batches.

Part of the worker surface (:mod:`cloud_agent.api.worker`), fenced the same
way: the worker token names the attempt and its lease generation, and an
attempt that lost its lease is answered 409. A runner sends its events in
batches, one transaction each.

The answer also says whether the job's owner has asked it to stop, read in the
append's own transaction. A runner uploads every few hundred milliseconds while
its turn's output flows, so it learns of a Stop from this answer well before
its next heartbeat.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Header, Response

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.worker import _lease_lost, _match_job, _worker_claims
from cloud_agent.schemas import (
    WorkerEventBatchRequest,
    WorkerEventBatchResponse,
    WorkerEventRequest,
)
from cloud_agent.task_titles import agent_title
from cloud_agent_shared.event_payloads import SESSION_TITLE
from cloud_agent_shared.subscription_models import MODELS_LISTED, listed_models
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

if TYPE_CHECKING:
    from cloud_agent.ports import (
        AttemptCommands,
        ConversationCommands,
        SubscriptionModelRepository,
    )
    from cloud_agent.ports.environments import EnvironmentWorkspaceRepository

router = APIRouter(prefix="/v1/agent", route_class=HostBodyLimitRoute)


class _EventStorage(Protocol):
    """The capabilities an event upload reaches the store for."""

    attempt_commands: AttemptCommands
    conversation_commands: ConversationCommands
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
    claims = _worker_claims(authorization)
    _match_job(claims, job_id)
    notified = await job_store.attempt_commands.notify_question_change(
        job_id=job_id,
        attempt_id=claims["attempt_id"],
        lease_generation=claims["lease_generation"],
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
    """Append normalized events, oldest first, in one fenced transaction.

    One token check, one lease check and one commit for the batch. Every event
    is stored or none is, and a replayed ``event_seq`` answers with the stored
    event's id, so a batch whose answer was lost is sent again whole.
    """
    job_store = require_store(store)
    claims = _worker_claims(authorization)
    _match_job(claims, job_id)
    appended = await job_store.attempt_commands.append_events(
        attempt_id=claims["attempt_id"],
        lease_generation=claims["lease_generation"],
        events=[(event.event_type, event.payload, event.event_seq) for event in body.events],
    )
    if appended is None:
        raise _lease_lost()
    # After the commit and in the batch's order: the receipt has its own
    # fenced transaction, which locks the job.
    for event in body.events:
        await _record_environment_preparation(job_store, job_id, claims, event)
        await _record_listed_models(job_store, job_id, claims, event)
        await _record_session_title(job_store, job_id, claims, event)
    return WorkerEventBatchResponse(
        event_ids=appended.event_ids, cancel_requested=appended.cancel_requested
    )


async def _record_environment_preparation(
    job_store: _EventStorage, job_id: str, claims: dict[str, Any], event: WorkerEventRequest
) -> None:
    """Keep an environment's preparation receipt once its event is stored."""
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
    """Keep the models a subscription CLI listed for the job's owner, once its event is stored.

    Only the model ids among what was reported, at most as many as a model
    connection lists; a report of none, or for an agent with no vendor,
    changes nothing. The store hears it only for a job on that agent's
    subscription.
    """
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
            attempt_id=claims["attempt_id"],
            lease_generation=claims["lease_generation"],
            runtime=str(runtime),
            models=models,
        )


async def _record_session_title(
    job_store: _EventStorage, job_id: str, claims: dict[str, Any], event: WorkerEventRequest
) -> None:
    """Name the conversation after the name its agent gave the session, once its event is stored.

    The name is tidied as a title first; one with no word left changes
    nothing. The store keeps it only for the conversation's first turn and
    only while its title is still the one taken from the prompt.
    """
    payload = event.payload
    if event.event_type != "lifecycle" or not payload or payload.get("phase") != SESSION_TITLE:
        return
    title = agent_title(payload.get("title"))
    if title is not None:
        await job_store.conversation_commands.adopt_agent_title(
            job_id=job_id,
            attempt_id=claims["attempt_id"],
            lease_generation=claims["lease_generation"],
            title=title,
        )

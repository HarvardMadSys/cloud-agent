"""The records that a host writes of its turn, fenced like :mod:`cloud_agent.api.worker`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Header

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.worker import _lease_lost, _worker_claims
from cloud_agent.domain.record_uploads import RecordUpload, read_records
from cloud_agent.schemas.worker_records import WorkerRecordsRequest, WorkerRecordsResponse
from cloud_agent.task_titles import agent_title
from cloud_agent_shared.subscription_models import listed_models
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

if TYPE_CHECKING:
    from cloud_agent.schemas.worker_records import WorkerTurnNews
    from cloud_agent.storage.assembly import Storage

router = APIRouter(prefix="/v1/agent", route_class=HostBodyLimitRoute)


@router.post("/worker/jobs/{job_id}/records", response_model=WorkerRecordsResponse, status_code=201)
async def worker_store_records(
    job_id: str,
    body: WorkerRecordsRequest,
    authorization: str | None = Header(None),
    store: Storage | None = Depends(get_storage),
) -> WorkerRecordsResponse:
    """Store the next records of a turn, and act on what its host says beside them.

    An upload sent again succeeds. The answer says whether the owner asked to stop.
    """
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    records, unread = read_records(body.records)
    cancel_requested = await job_store.attempt_commands.store_upload(
        **claims,
        upload=RecordUpload(
            number=body.number,
            records=records,
            unread=unread,
            prompt_delivered=body.turn.prompt_delivered,
            waiting_for_sign_in=body.turn.waiting_for_sign_in,
        ),
    )
    if cancel_requested is None:
        raise _lease_lost()
    # After the commit, and for an upload sent again too: each of these has a fenced transaction of
    # its own, which locks the job, and changes nothing the second time.
    await _act_on(job_store, job_id, claims, body.turn)
    return WorkerRecordsResponse(cancel_requested=cancel_requested)


async def _act_on(
    store: Storage, job_id: str, claims: dict[str, Any], news: WorkerTurnNews
) -> None:
    if news.environment is not None:
        await store.environments.record_worker_environment_preparation(
            job_id, claims["attempt_id"], claims["lease_generation"], news.environment
        )
    listed = news.listed_models
    models = listed_models(listed.models) if listed is not None else ()
    if listed is not None and models and listed.runtime in SUBSCRIPTION_VENDORS:
        await store.subscription_models.record_listed_models(
            job_id=job_id, **claims, runtime=listed.runtime, models=models
        )
    title = agent_title(news.session_title)
    if title is not None:
        await store.conversation_commands.adopt_agent_title(job_id=job_id, **claims, title=title)

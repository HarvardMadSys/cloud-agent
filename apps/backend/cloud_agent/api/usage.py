"""Owner-scoped reads of a job's usage: what its agent reported."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api._task_ids import TurnId  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.attempt_totals import sum_tokens
from cloud_agent.schemas.usage import JobUsageResponse
from cloud_agent.usage.turn_report import usage_source
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1", tags=["agent"], dependencies=[Depends(never_cached)])


async def job_usage_response(
    store: Storage, *, job_id: str, user_id: str
) -> JobUsageResponse | None:
    """An owner's job usage, or ``None`` when the job is not theirs.

    It has the version of the read, so a tab holding a read and a pushed one keeps the newer.
    """
    turn = await store.trajectories.own_turn(job_id, user_id=user_id)
    if turn is None:
        return None
    return JobUsageResponse(
        runtime=sum_tokens(turn.attempts),
        source=usage_source(turn.model_connection_id),
        version=turn.version,
    )


@router.get("/turns/{turn_id}/usage", response_model=JobUsageResponse)
async def get_job_usage(
    job_id: TurnId,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> JobUsageResponse:
    """Read what one owned job's agent reported about its model use."""
    job_store = require_store(store)
    usage = await job_usage_response(job_store, job_id=job_id, user_id=user["user_id"])
    if usage is None:
        raise typed_error(404, "not_found", f"No such agent job: {job_id}")
    log_context.add(job_id=job_id)
    return usage

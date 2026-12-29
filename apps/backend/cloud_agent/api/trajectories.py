"""What an owner's turns did: a conversation's trajectory, and the parts of it read alone."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Annotated, Any, Final

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import Response
from pydantic import Field

from cloud_agent.api._owner_auth import _require_owned_job, require_agent_owner
from cloud_agent.api._revalidation import revalidated_json
from cloud_agent.api._trajectory_views import (
    history_json,
    record_json,
    timing_fields,
    trajectory_fields,
)
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.domain.trajectory import HistoryPlace
from cloud_agent.schemas.trajectory import (
    MAX_SPANS,
    MAX_TIMED_ATTEMPTS,
    AgentAttemptRecords,
    AgentAttemptTrajectory,
    AgentThreadTrajectory,
    AgentTrajectoryAttemptTiming,
    AgentTrajectoryJobTiming,
    AgentTrajectoryTimingRequest,
    AgentTrajectoryTimingResponse,
)
from cloud_agent_shared import log_context
from cloud_agent_shared.storable_fields import (
    BIGINT_MAX,
    INTEGER_MAX,
    DbBigint,
    DbInteger,
)
from cloud_agent_shared.trajectory.facts import (
    Kind,  # noqa: TC001 — as above.
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1/agent", tags=["trajectory"])

#: The spans of a page of history, and the records of a page of a log.
_PAGE_SIZE: Final = 1_000
#: A place in a history, as a page names the next one.
_PLACE_PATTERN: Final = r"^[0-9]{1,19}\.[0-9]{1,10}\.[0-9]{1,10}$"


def _place(text: str) -> HistoryPlace:
    attempt_id, opened, seq = map(int, text.split("."))
    if attempt_id > BIGINT_MAX or max(opened, seq) > INTEGER_MAX:
        raise HTTPException(status_code=422, detail="No page is before this place")
    return HistoryPlace(attempt_id, opened, seq)


@router.get("/jobs/{job_id}/thread/trajectory", response_model=AgentThreadTrajectory)
async def read_thread_trajectory(
    request: Request,
    job_id: str,
    after: Annotated[
        DbBigint, Query(ge=0, description="Return only attempts with a higher id than this.")
    ] = 0,
    before: Annotated[
        str | None,
        Query(pattern=_PLACE_PATTERN, description="The `next` of the page before this one."),
    ] = None,
    limit: int = Query(_PAGE_SIZE, ge=1, le=_PAGE_SIZE),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> Response:
    """What was done in the conversation that a turn is in, the newest attempts first.

    Each attempt comes with its spans and their texts, up to ``limit`` spans in a page. Processes
    and the requests to a model's provider are left out; an attempt's own read has them.
    """
    page = await require_store(store).trajectories.history(
        job_id=job_id,
        user_id=user["user_id"],
        after=after,
        before=None if before is None else _place(before),
        limit=limit,
    )
    if page is None:
        raise HTTPException(status_code=404, detail="Job not found")
    log_context.add(job_id=job_id)
    return revalidated_json(request, history_json(page).encode())


@router.get(
    "/jobs/{job_id}/attempts/{attempt_id}/records",
    response_model=AgentAttemptRecords,
)
async def read_attempt_records(
    job_id: str,
    attempt_id: int = Path(ge=1, le=BIGINT_MAX),
    span: Annotated[
        list[Annotated[DbInteger, Field(ge=-INTEGER_MAX)]] | None,
        Query(max_length=_PAGE_SIZE, description="Return only the records of these spans."),
    ] = None,
    after: Annotated[
        DbInteger, Query(ge=0, description="Return records with a higher `seq` than this.")
    ] = 0,
    limit: int = Query(_PAGE_SIZE, ge=1, le=_PAGE_SIZE),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> Response:
    """The log of one attempt of the caller's turn, as it is stored."""
    trajectory_store = require_store(store)
    await _require_owned_job(trajectory_store.conversation_queries, job_id, user)
    page = await trajectory_store.trajectories.records(
        job_id=job_id, attempt_id=attempt_id, spans=span, after=after, limit=limit
    )
    if page is None:
        raise HTTPException(status_code=404, detail="Attempt not found")
    items = ",".join(record_json(record, stored_at=True) for record in page.records)
    content = (
        f'{{"records":[{items}],"has_more":{json.dumps(page.more)},'
        f'"whole":{json.dumps(page.whole)}}}'
    )
    return Response(content, media_type="application/json")


@router.post("/jobs/trajectory-telemetry", response_model=AgentTrajectoryTimingResponse)
async def read_attempt_times(
    body: AgentTrajectoryTimingRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentTrajectoryTimingResponse:
    """When each attempt of some of the caller's turns ran, and how long its tools did."""
    turns = await require_store(store).trajectories.attempts(
        body.job_ids, user_id=user["user_id"], limit=MAX_TIMED_ATTEMPTS + 1
    )
    if sum(map(len, turns.values())) > MAX_TIMED_ATTEMPTS:
        raise HTTPException(status_code=413, detail="Too many attempts in trajectory batch")
    if len(turns) != len(body.job_ids):
        raise HTTPException(status_code=404, detail="Job not found")
    return AgentTrajectoryTimingResponse(
        jobs=[
            AgentTrajectoryJobTiming(
                job_id=job_id,
                attempts=[
                    AgentTrajectoryAttemptTiming(**timing_fields(attempt))
                    for attempt in turns[job_id]
                ],
            )
            for job_id in body.job_ids
        ]
    )


@router.get(
    "/jobs/{job_id}/attempts/{attempt_id}/trajectory",
    response_model=AgentAttemptTrajectory,
)
async def read_attempt_trajectory(
    job_id: str,
    attempt_id: int = Path(ge=1, le=2**63 - 1),
    kind: list[Kind] = Query(description="The kinds of span to read."),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentAttemptTrajectory:
    """One attempt of the caller's turn with its spans, which hold no text."""
    trajectory_store = require_store(store)
    await _require_owned_job(trajectory_store.conversation_queries, job_id, user)
    trajectory = await trajectory_store.trajectories.attempt(
        job_id=job_id, attempt_id=attempt_id, kinds=kind, limit=MAX_SPANS
    )
    if trajectory is None:
        raise HTTPException(status_code=404, detail="Attempt not found")
    return AgentAttemptTrajectory(**trajectory_fields(trajectory))

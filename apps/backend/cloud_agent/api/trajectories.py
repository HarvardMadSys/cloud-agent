"""What an owner's turns did: when their attempts ran, and the spans of one of them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from cloud_agent.api._owner_auth import _require_owned_job, require_agent_owner
from cloud_agent.api._trajectory_views import timing_fields, trajectory_fields
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.schemas.trajectory import (
    MAX_SPANS,
    MAX_TIMED_ATTEMPTS,
    AgentAttemptTrajectory,
    AgentTrajectoryAttemptTiming,
    AgentTrajectoryJobTiming,
    AgentTrajectoryTimingRequest,
    AgentTrajectoryTimingResponse,
)
from cloud_agent_shared.trajectory.facts import (
    Kind,  # noqa: TC001 — FastAPI resolves it.
)

if TYPE_CHECKING:
    from cloud_agent.ports import ConversationQueries, Trajectories


class _TrajectoryStorage(Protocol):
    """The capabilities these reads reach for."""

    conversation_queries: ConversationQueries
    trajectories: Trajectories


router = APIRouter(prefix="/v1/agent", tags=["trajectory"])


@router.post("/jobs/trajectory-telemetry", response_model=AgentTrajectoryTimingResponse)
async def read_attempt_times(
    body: AgentTrajectoryTimingRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TrajectoryStorage | None = Depends(get_storage),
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
    store: _TrajectoryStorage | None = Depends(get_storage),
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

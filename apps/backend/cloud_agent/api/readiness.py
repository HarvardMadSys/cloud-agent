"""``GET /readyz``: whether the control plane can do its work now."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from cloud_agent.workers.process_services import MainServices, ReadinessCheck, services_of

router = APIRouter()


class ReadinessView(BaseModel):
    """Whether the control plane is ready, and the checks that say it is not."""

    status: Literal["ready", "unavailable"]
    failed: list[ReadinessCheck]


@router.get("/readyz", responses={503: {"model": ReadinessView}})
async def readyz(request: Request, response: Response) -> ReadinessView:
    """Readiness: the database answers, the essential loops run and turns can start.

    Do not restart the control plane on it: a restart does not bring back a database.
    """
    failed = await services_of(request.app, MainServices).readiness.failed_checks()
    response.headers["Cache-Control"] = "no-store"
    if failed:
        response.status_code = 503
    return ReadinessView(status="unavailable" if failed else "ready", failed=list(failed))

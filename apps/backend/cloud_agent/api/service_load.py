"""How loaded the service is, for the page a task is started from.

One word and nothing else: no counts and no host names leave here.
"""

from __future__ import annotations

from typing import Any, Protocol

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.application.service_load import ServiceLoad, ServiceLoadReader
from cloud_agent.ports import HostPoolRepository  # noqa: TC001 — FastAPI reads the annotation.


class ServiceLoadResponse(BaseModel):
    """Whether a task started now would start as usual."""

    model_config = ConfigDict(extra="forbid")

    level: ServiceLoad = Field(
        description=(
            "`normal`; `busy` (most of the servers' places for tasks are taken, so a new task "
            "may start slower); or `full` (none is free, so a new task waits for one). "
            "`normal` too when the load could not be measured, and when no server takes new "
            "tasks at all, which `GET /v1/agent/queue-status` reports. It changes at most "
            "every half minute and falls back only after the load has stayed lower."
        )
    )


class _LoadStorage(Protocol):
    host_pool: HostPoolRepository


_READER = ServiceLoadReader()


def get_service_load_reader() -> ServiceLoadReader:
    """This process's one reader, so every open page shares its look."""
    return _READER


def _no_store(response: Response) -> None:
    """A kept answer would show load that has passed."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/v1/agent", tags=["jobs"], dependencies=[Depends(_no_store)])


@router.get("/service-load", response_model=ServiceLoadResponse)
async def service_load(
    _user: dict[str, Any] = Depends(require_agent_owner),
    store: _LoadStorage | None = Depends(get_storage),
    reader: ServiceLoadReader = Depends(get_service_load_reader),
) -> ServiceLoadResponse:
    """The load level; never an error of its own."""
    try:
        host_pool = None if store is None else store.host_pool
        return ServiceLoadResponse(level=await reader.level(host_pool))
    except Exception:
        return ServiceLoadResponse(level="normal")

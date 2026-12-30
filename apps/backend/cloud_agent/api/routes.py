"""The agent API's single mount point: surface routers behind one prefix.

FastAPI tries routes in mount order, twice per request, so the busiest come first.
"""

from __future__ import annotations

from fastapi import APIRouter

from cloud_agent.api import (
    catalog,
    changes,
    config,
    file_restores,
    jobs,
    kept_logins,
    native_memories,
    projects,
    prompt_rewrite,
    source_control,
    tasks,
    threads,
    turns,
    worker,
    worker_events,
    worker_records,
    workspace,
)

router = APIRouter()

#: Tests walk these, since ``router.routes`` holds lazy include wrappers.
SURFACE_ROUTERS = (
    worker_records.router,
    worker_events.router,
    worker.router,
    kept_logins.worker_router,
    native_memories.worker_router,
    tasks.router,
    threads.router,
    changes.router,
    config.router,
    source_control.router,
    jobs.router,
    prompt_rewrite.router,
    catalog.router,
    projects.router,
    turns.router,
    workspace.router,
    file_restores.router,
)

for _surface in SURFACE_ROUTERS:
    router.include_router(_surface)

"""Handing one host the profiling configuration it should act on; the runner polls it.

The answer is the deployment's configuration, not a permission or an acknowledgement.
The host refuses a revision lower than the one it applied, so a delayed answer cannot
put a stopped experiment back into force.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request, Response

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api.deps import get_storage
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.application.profiling_control import (
    DEFAULT_MAX_OPERATIONS,
    ProfilingControlService,
)
from cloud_agent.profiling.profiling_control_config import profiling_control_deployment
from cloud_agent.workers.process_services import MainServices, services_of
from cloud_agent_shared.operation_profiling import MODE_ADMIN, profile_mode

if TYPE_CHECKING:
    from cloud_agent.application.profiling_control import PolicySnapshots
    from cloud_agent.storage.assembly import Storage


router = APIRouter(
    prefix="/v1/agent/hosts", tags=["host-profiling"], route_class=HostBodyLimitRoute
)


@router.post("/profiling-policy", dependencies=[Depends(authenticate_host)])
async def read_host_profiling_policy(
    request: Request, response: Response, store: Storage | None = Depends(get_storage)
) -> dict[str, Any]:
    """Return the profiling policy the calling host must apply."""
    response.headers["Cache-Control"] = "no-store"
    return await build_policy_for_host(
        store, services_of(request.app, MainServices).host_policy_snapshots
    )


async def build_policy_for_host(
    store: Storage | None, snapshots: PolicySnapshots | None = None
) -> dict[str, Any]:
    """Build the configuration answer; ``snapshots`` is a read shared among asking hosts."""
    now = datetime.now(UTC)
    mode = profile_mode()
    if store is None:
        return {"mode": mode, "revision": 0, "run": None, "server_time": now}
    service = ProfilingControlService(
        store=store,
        deployment=profiling_control_deployment(),
    )
    # Not the Admin card's read, whose cost grows with every row the run has stored.
    if snapshots is None:
        snapshot = await service.policy_snapshot(now=now)
    else:
        snapshot = await snapshots.read(service, now=now)
    run = snapshot.get("run") if snapshot.get("run_active") else None
    policy_run = None
    if mode == MODE_ADMIN and run is not None:
        policy_run = {
            "run_id": str(run["run_id"]),
            "operations": [str(item) for item in run.get("operations") or ()],
            "target": {str(key): str(value) for key, value in (run.get("target") or {}).items()},
            "expires_at": run["expires_at"],
            "continuous": run.get("continuous") is True,
            "max_operations": 0 if run.get("continuous") is True else DEFAULT_MAX_OPERATIONS,
        }
    return {
        "mode": mode,
        "revision": int(snapshot.get("revision") or 0),
        "run": policy_run,
        "server_time": now,
    }

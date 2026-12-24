"""Starting and stopping operation measurement from the Admin page.

* The revision the caller saw travels with the request, so of two
  administrators pressing Start from the same page, one loses and is told the
  number to re-read.
* The request id is the caller's: a retried Start answers with the same
  experiment.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    require_store,
    verify_admin_access,
)
from cloud_agent.api.errors import error_detail, typed_error
from cloud_agent.application.profiling_control import (
    STATUS_UNAVAILABLE,
    STATUS_UNMANAGED,
    ProfilingControlService,
    Refusal,
)
from cloud_agent.domain.profiling_control import (
    CONTROL_REFUSED_INVALID,
    CONTROL_REFUSED_NOT_ADMIN_MODE,
    ControlCommandResult,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.profiling.profiling_control_config import (
    profiling_control_deployment,
)
from cloud_agent.schemas.measurement_views import (
    ProfilingCommandResponse,
    ProfilingControlSnapshot,
    published,
)
from cloud_agent_shared.operation_profiling import (
    ENV_PROFILING_MODE,
    MODE_ADMIN,
    MODE_DISABLED,
    MODE_ENVIRONMENT,
    profile_mode,
)
from cloud_agent_shared.storable_fields import BIGINT_MAX

logger = get_logger(__name__)


class _ControlStorage(Protocol):
    profiling_control: Any
    host_pool: Any
    audit: Any


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


def _service(store: _ControlStorage) -> ProfilingControlService:
    return ProfilingControlService(
        control=store.profiling_control,
        deployment=profiling_control_deployment(),
    )


@router.get("/profiling-control", **published(ProfilingControlSnapshot))
async def get_profiling_control(
    store: _ControlStorage | None = Depends(get_storage),
) -> dict[str, Any]:
    """Return the control mode, the current experiment and what has confirmed it."""
    mode = profile_mode()
    now = datetime.now(UTC)
    if mode != MODE_ADMIN:
        # Same shape as a real answer, so the page needs no special case.
        return {
            "deployment": profiling_control_deployment(),
            "mode": mode,
            "configured": False,
            "revision": 0,
            "server_time": now,
            "status": STATUS_UNMANAGED if mode == MODE_ENVIRONMENT else STATUS_UNAVAILABLE,
            "run": None,
            "run_active": False,
            "last_stopped_run": None,
            "stored_samples": 0,
            "budget_scope": "producer_instance",
            "budget_note": "",
            "sync_note": "",
            "operations": {"selectable": {}, "all": []},
            "bounds": {},
        }
    return {**await _service(require_store(store)).control_snapshot(now=now), "mode": mode}


@router.post("/profiling-runs", **published(ProfilingCommandResponse, 201))
async def start_profiling_run(
    request: Request,
    payload: dict[str, Any],
    store: _ControlStorage | None = Depends(get_storage),
    admin_id: str = Depends(verify_admin_access),
) -> dict[str, Any]:
    """Create and start one measurement experiment."""
    moment = datetime.now(UTC)
    _require_admin_mode()
    _reject_unknown_keys(
        payload,
        {"request_id", "expected_revision", "operations", "target", "duration_seconds"},
    )
    store = require_store(store)
    service = _service(store)
    validated = service.validate_start(
        request_id=str(payload.get("request_id") or ""),
        expected_revision=_as_int(payload.get("expected_revision")),
        operations=_as_operations(payload.get("operations")),
        host=_as_host(payload.get("target")),
        duration_seconds=None
        if payload.get("duration_seconds") is None
        else _as_int(payload["duration_seconds"]),
        actor_id=admin_id,
        known_hosts=await _known_hosts(store),
    )
    if isinstance(validated, Refusal):
        return await _settle(request, store, admin_id, "start", validated)
    return await _settle(
        request,
        store,
        admin_id,
        "start",
        await service.start(validated, now=moment),
        operations=list(validated.operations),
        host=validated.host,
        duration_seconds=validated.duration_seconds,
    )


@router.post("/profiling-runs/{run_id}/stop", **published(ProfilingCommandResponse))
async def stop_profiling_run(
    run_id: str,
    request: Request,
    payload: dict[str, Any],
    store: _ControlStorage | None = Depends(get_storage),
    admin_id: str = Depends(verify_admin_access),
) -> dict[str, Any]:
    """Stop the named experiment."""
    moment = datetime.now(UTC)
    _require_admin_mode()
    _reject_unknown_keys(payload, {"request_id", "reason"})
    store = require_store(store)
    service = _service(store)
    validated = service.validate_stop(
        request_id=str(payload.get("request_id") or ""),
        run_id=run_id,
        actor_id=admin_id,
        reason=str(payload.get("reason") or "stopped"),
    )
    result = (
        validated if isinstance(validated, Refusal) else await service.stop(validated, now=moment)
    )
    return await _settle(request, store, admin_id, "stop", result, run_id=run_id)


async def _settle(
    request: Request,
    store: _ControlStorage,
    admin_id: str,
    command: Literal["start", "stop"],
    result: Refusal | ControlCommandResult,
    **details: Any,
) -> dict[str, Any]:
    """Audit one Start or Stop, then answer it or refuse it."""
    if isinstance(result, Refusal):
        accepted = False
        details = {"outcome": "refused", "reason": result.reason, **details}
    else:
        accepted = result.accepted
        details = {
            "outcome": result.kind,
            "run_id": result.run_id,
            "revision": result.revision,
            **details,
            **({} if accepted else {"reason": result.reason}),
        }
    # A refused command changed nothing; the Audit log must not read it as done.
    await log_admin_action(
        store,
        get_client_ip(request),
        "agent.profiling.start" if command == "start" else "agent.profiling.stop",
        details,
        success=accepted,
        actor_id=admin_id,
    )
    if isinstance(result, Refusal):
        control = await store.profiling_control.get_control_state(
            deployment=profiling_control_deployment()
        )
        raise _refusal(result, revision=int(control["revision"]) if control else 0)
    if not accepted:
        raise _refusal(
            Refusal(result.reason, result.detail), revision=result.revision, run_id=result.run_id
        )
    _wake_policy_loop(request)
    return {
        "control": {
            **await _service(store).control_snapshot(now=datetime.now(UTC)),
            "mode": MODE_ADMIN,
        },
        "run_id": details["run_id"],
        "revision": result.revision,
    }


def _wake_policy_loop(request: Request) -> None:
    """Have this process read the control row now; others find it at their next pass."""
    worker = getattr(request.app.state, "profiling_policy_worker", None)
    if worker is not None:
        worker.wake()
    snapshots = getattr(request.app.state, "host_policy_snapshots", None)
    if snapshots is not None:
        snapshots.invalidate()


async def _known_hosts(store: _ControlStorage) -> list[str] | None:
    """Return the enrolled host names, or ``None`` when they cannot be read.

    ``None`` skips the check: a pool that cannot be read must not turn every
    Start into "unknown host".
    """
    try:
        hosts = await store.host_pool.list_runner_hosts()
    except Exception:  # pragma: no cover - a read that must not block a Start
        logger.warning("agent_profiling_host_list_failed", exc_info=True)
        return None
    return [str(item.get("host")) for item in hosts if item.get("host")]


def _require_admin_mode() -> None:
    """Refuse a command in a deployment the Admin API does not control."""
    mode = profile_mode()
    if mode == MODE_ADMIN:
        return
    message = (
        "operation profiling is disabled for this deployment; set "
        f"{ENV_PROFILING_MODE}=admin to enable Admin control"
        if mode == MODE_DISABLED
        else "operation profiling is managed by deployment configuration, so there is "
        "nothing for the Admin API to start or stop"
    )
    raise _refusal(Refusal(CONTROL_REFUSED_NOT_ADMIN_MODE, message), revision=0)


def _reject_unknown_keys(payload: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(payload.keys() - allowed)
    if unknown:
        raise typed_error(422, CONTROL_REFUSED_INVALID, f"Unsupported request field: {unknown[0]}.")


def _as_int(value: Any) -> int:
    """Return a bounded integer, or a value the validator will refuse."""
    if isinstance(value, bool) or value is None:
        return -1
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return -1
    return number if 0 <= number <= BIGINT_MAX else -1


def _as_operations(value: Any) -> list[str]:
    """Return the operation names a body named, or an empty list."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return []


def _as_host(target: Any) -> str | None:
    """Return the host a target names, or ``None`` for All hosts."""
    if not isinstance(target, dict):
        return None
    host = target.get("host")
    if host is None:
        return None
    text = str(host).strip()
    return text or None


def _refusal(refusal: Refusal, *, revision: int, run_id: str | None = None) -> HTTPException:
    """Return the HTTP error one refusal becomes; 409 means "re-read and try again"."""
    return HTTPException(
        status_code=422 if refusal.reason == CONTROL_REFUSED_INVALID else 409,
        detail=error_detail(
            refusal.reason,
            refusal.detail,
            revision=revision,
            **{"run_id": run_id} if run_id else {},
        ),
    )

"""Admin inventory of running retained sandbox containers across all owners."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    require_store,
    verify_admin_access,
)
from cloud_agent.domain.cursors import LONGEST_SNAPSHOT_CURSOR, decode_cursor
from cloud_agent.domain.host_pool import SILENT_HOST_HANDOVER_SECONDS
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_archive.sandbox_archive import (
    S3SandboxArchiveStore,
    SandboxArchiveError,
    SandboxArchiveMissing,
    SandboxArchiveVerificationError,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    SandboxManagerUrlRefused,
    sandbox_manager_configuration_error,
    sandbox_manager_for_host,
)
from cloud_agent.schemas.admin_sandbox_inventory import (
    AdminSandboxInventoryPage,
    SandboxInventoryCursor,
    inventory_scope,
)
from cloud_agent.schemas.admin_sandboxes import (
    AdminSandboxArchiveRequest,
    AdminSandboxDeleteRequest,
    AdminSandboxDetail,
    AdminSandboxHistoryPage,
    AdminSandboxList,
    AdminSandboxStopRequest,
    SandboxCursor,
    SandboxHistoryCursor,
    SandboxStateFilter,
    sandbox_cursor_scope,
    sandbox_history_cursor_scope,
)

if TYPE_CHECKING:
    from cloud_agent.ports import HostPoolRepository, SandboxRepository
    from cloud_agent.ports.admin_queries import AdminSandboxQueries
    from cloud_agent.ports.sandbox import LostRestorePoint


logger = get_logger(__name__)

#: How an administrator goes on where a chat's owner cannot stop its message or delete it.
_CLOSED_ACCOUNTS = (
    "Chats of a closed account do not count, so for a suspended owner, close the account."
)


class _AdminSandboxesStorage(Protocol):
    """The purpose-built inventory capability this route reaches for."""

    admin_sandboxes: AdminSandboxQueries
    sandbox: SandboxRepository
    host_pool: HostPoolRepository


async def _refresh_terminal_activity(
    detail: AdminSandboxDetail, storage: _AdminSandboxesStorage
) -> str | None:
    """Record the owning sandbox manager's current terminal census of the group.

    The heartbeat's can be missing or 90 seconds old. A failed probe leaves terminal activity
    unknown and stopping disabled.
    """
    sandbox = detail.sandbox
    host = await storage.host_pool.get_host(host=sandbox.host)
    try:
        sandbox_manager = None if host is None else sandbox_manager_for_host(host)
    except SandboxManagerUrlRefused:
        sandbox_manager = None
    if sandbox_manager is None:
        return "Terminal activity is unavailable. Check the host's sandbox manager connection."
    try:
        rows = await sandbox_manager.list_sandboxes(thread_id=sandbox.origin_thread_id, timeout=5)
    except SandboxManagerError:
        return (
            "The host's sandbox manager is unavailable. Restore its connection and refresh details."
        )
    row = next((row for row in rows if row.get("sandbox_id") == sandbox.id), None)
    if (
        row is None
        or row.get("container_id") != sandbox.container_id
        or row.get("generation") != sandbox.generation
        or row.get("origin_thread_id") != sandbox.origin_thread_id
        or row.get("running") is not True
    ):
        return "The host's container changed. Refresh details before stopping it."
    count = row.get("terminal_count")
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 4096:
        return "The host's sandbox manager reported no usable terminal count. Refresh details."
    recorded = await storage.sandbox.record_terminal_observation(
        sandbox_id=sandbox.id,
        host=sandbox.host,
        generation=sandbox.generation,
        container_id=sandbox.container_id or "",
        terminal_count=count,
    )
    if not recorded:
        return "The host's container changed. Refresh details before stopping it."
    return None


def _terminal_activity_needs_refresh(detail: AdminSandboxDetail) -> bool:
    """Whether a running group's census is missing or older than the stop command accepts."""
    sandbox = detail.sandbox
    observed = sandbox.terminal_count_observed_at
    return sandbox.state == "running" and (
        sandbox.terminal_count is None
        or observed is None
        or (detail.observed_at - observed).total_seconds() > 90
    )


async def _confirm_force_delete_stopped(
    detail: AdminSandboxDetail, storage: _AdminSandboxesStorage
) -> str:
    """Require fresh host proof that the exact retained container is stopped or dead, and idle."""
    sandbox = detail.sandbox
    host = await storage.host_pool.get_host(host=sandbox.host)
    try:
        sandbox_manager = None if host is None else sandbox_manager_for_host(host)
    except SandboxManagerUrlRefused:
        sandbox_manager = None
    if sandbox_manager is None:
        logger.warning(
            "Force deletion has no configured owning sandbox manager",
            extra={
                "event": "agent_sandbox_delete_verification_failed",
                "sandbox_id": sandbox.id,
                "host": sandbox.host,
                "sandbox_manager_status": 503,
                "failure_type": "configuration",
            },
        )
        raise HTTPException(
            status_code=503,
            detail=sandbox_manager_configuration_error(host)
            or "The owning host's sandbox manager is unavailable. Check its configuration and retry deletion.",
        )
    try:
        row = await sandbox_manager.shared_chat_sandbox_status(sandbox.origin_thread_id, timeout=5)
    except SandboxManagerError as exc:
        if exc.status_code in {404, 410}:
            raise HTTPException(
                status_code=409,
                detail="The host's container changed or is missing. Refresh details before force deleting it.",
            ) from None
        if exc.status_code in {401, 403}:
            message = (
                "The owning host's sandbox manager rejected the control plane's credential. "
                "Check in Admin > Servers that its update has finished. If the host and worker signing key "
                "was replaced, set the server up again."
            )
        elif isinstance(exc.__cause__, httpx.TimeoutException):
            message = (
                "The owning host's sandbox manager timed out while checking the sandbox. "
                "Check the sandbox manager and Docker responsiveness, then refresh details and retry deletion."
            )
        elif isinstance(exc.__cause__, httpx.HTTPError):
            message = (
                "The control plane cannot connect to the owning host's sandbox manager. "
                "Check its advertised URL and reverse SSH tunnel, then retry deletion. "
                "If the host is gone, use Remove stale entry once its heartbeat is stale."
            )
        else:
            message = (
                "The owning host's sandbox manager could not report the sandbox's stopped and idle "
                "status. Check sandbox manager readiness and host logs, then refresh details and retry deletion."
            )
        logger.warning(
            "Force deletion could not verify the owning sandbox",
            extra={
                "event": "agent_sandbox_delete_verification_failed",
                "sandbox_id": sandbox.id,
                "host": sandbox.host,
                "sandbox_manager_status": exc.status_code,
                "failure_type": type(exc.__cause__).__name__
                if exc.__cause__
                else type(exc).__name__,
            },
        )
        raise HTTPException(
            status_code=503,
            detail=message,
        ) from None
    if (
        row.get("thread_id") != sandbox.origin_thread_id
        or row.get("origin_thread_id") != sandbox.origin_thread_id
        or row.get("sandbox_id") != sandbox.id
        or row.get("container_id") != sandbox.container_id
        or row.get("generation") != sandbox.generation
    ):
        raise HTTPException(
            status_code=409,
            detail="The host's container changed. Refresh details before force deleting it.",
        )
    if row.get("running") is True:
        raise HTTPException(
            status_code=409,
            detail="The host still reports this sandbox as running. Stop it before deleting it.",
        )
    docker_status = row.get("docker_status")
    if row.get("running") is not False or docker_status not in {"stopped", "dead"}:
        raise HTTPException(
            status_code=409,
            detail="The host cannot prove that this container is stopped or dead.",
        )
    terminal_count = row.get("terminal_count")
    operation_count = row.get("operation_count")
    counts_valid = (
        not isinstance(terminal_count, bool)
        and isinstance(terminal_count, int)
        and not isinstance(operation_count, bool)
        and isinstance(operation_count, int)
    )
    if (
        not counts_valid
        or terminal_count != 0
        or operation_count != 0
        or row.get("busy") is not False
        or row.get("group_busy") is not False
        or row.get("snapshotting") is not False
    ):
        raise HTTPException(
            status_code=409,
            detail="The host reports active or unknown sandbox work. Wait until it is idle.",
        )
    return str(docker_status)


def get_admin_sandbox_queries(
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> AdminSandboxQueries:
    """Expose only metadata inventory reads to the admin route."""
    return require_store(store).admin_sandboxes


def _no_store(response: Response) -> None:
    """Keep this live cross-user inventory out of browser and proxy caches."""
    response.headers["Cache-Control"] = "no-store"


async def admin_sandbox_deletion_available(
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> bool:
    """Whether the stored sandbox archive policy is enabled, without contacting S3."""
    archives = await S3SandboxArchiveStore.for_deployment(require_store(store).host_pool)
    return archives.available


router = APIRouter(
    prefix="/admin/agent/sandboxes",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


@router.get("", response_model=AdminSandboxList | AdminSandboxInventoryPage)
async def list_admin_sandboxes(
    cursor: str | None = Query(None, max_length=32768),
    limit: int = Query(100, ge=1, le=200),
    state: SandboxStateFilter = Query("running"),
    include_archived: bool = Query(False),
    sync: bool = Query(False),
    queries: AdminSandboxQueries = Depends(get_admin_sandbox_queries),
) -> AdminSandboxList | AdminSandboxInventoryPage:
    """List lifecycle metadata, defaulting to retained running containers."""
    try:
        if sync:
            inventory_cursor = decode_cursor(
                cursor,
                SandboxInventoryCursor,
                inventory_scope(state, include_archived, limit),
                longest=LONGEST_SNAPSHOT_CURSOR,
            )
            return await queries.inventory.read(
                cursor=inventory_cursor, limit=limit, state=state, include_archived=include_archived
            )
        parsed = decode_cursor(cursor, SandboxCursor, sandbox_cursor_scope(state, include_archived))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await queries.list_sandboxes(
        cursor=parsed, limit=limit, state=state, include_archived=include_archived
    )


@router.get("/{sandbox_id}/history", response_model=AdminSandboxHistoryPage)
# COMPAT(remove-after=2027-01-31): every page that was open at the rename is closed.
@router.get(
    "/{sandbox_id}/trajectory", response_model=AdminSandboxHistoryPage, include_in_schema=False
)
async def get_admin_sandbox_history(
    sandbox_id: str,
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(100, ge=1, le=200),
    queries: AdminSandboxQueries = Depends(get_admin_sandbox_queries),
) -> AdminSandboxHistoryPage:
    """Read one sandbox's newest-first lifecycle without private session content."""
    try:
        parsed = decode_cursor(
            cursor,
            SandboxHistoryCursor,
            sandbox_history_cursor_scope(sandbox_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    history = await queries.history(sandbox_id, cursor=parsed, limit=limit)
    if history is None:
        raise HTTPException(status_code=404, detail="Sandbox not found.")
    return history


@router.get("/{sandbox_id}", response_model=AdminSandboxDetail)
async def get_admin_sandbox(
    sandbox_id: str,
    queries: AdminSandboxQueries = Depends(get_admin_sandbox_queries),
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> AdminSandboxDetail:
    """Inspect safe container metadata and its current member identities."""
    detail = await queries.detail(sandbox_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Sandbox not found.")
    detail = AdminSandboxDetail.model_validate(detail)
    if _terminal_activity_needs_refresh(detail):
        error = await _refresh_terminal_activity(detail, require_store(store))
        if error is not None:
            detail.terminal_activity_error = error
        else:
            refreshed = await queries.detail(sandbox_id)
            if refreshed is not None:
                detail = AdminSandboxDetail.model_validate(refreshed)
    return detail


async def _set_admin_archived(
    sandbox_id: str,
    payload: AdminSandboxArchiveRequest,
    request: Request,
    admin: str,
    store: _AdminSandboxesStorage | None,
    *,
    archived: bool,
    allow_stale_host: bool = False,
) -> AdminSandboxDetail:
    """Keep reviewed removal and restore on the same atomic audit boundary."""
    storage = require_store(store)
    result = await storage.sandbox.set_admin_archived(
        sandbox_id=sandbox_id,
        generation=payload.generation,
        container_id=payload.container_id,
        last_activity_at=payload.last_activity_at,
        archived=archived,
        actor_id=admin,
        admin_ip=get_client_ip(request),
        allow_stale_host=allow_stale_host,
    )
    errors = {
        "not_found": (404, "Sandbox not found."),
        "stale": (409, "Sandbox activity or container changed. Refresh before changing it."),
        "not_stopped": (409, "Only a stopped sandbox can be removed from inventory."),
        "host_online": (
            409,
            "The owning host is still reporting. Refresh details or stop the sandbox before removing it.",
        ),
        "busy": (409, "Sandbox has an active turn, operation, or snapshot. Wait until it is idle."),
    }
    if result != "accepted":
        status, message = errors[result]
        raise HTTPException(status_code=status, detail=message)
    detail = await storage.admin_sandboxes.detail(sandbox_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Sandbox not found.")
    return detail


@router.post("/{sandbox_id}/archive", response_model=AdminSandboxDetail)
async def archive_admin_sandbox(
    sandbox_id: str,
    payload: AdminSandboxArchiveRequest,
    request: Request,
    stale: bool = Query(
        False,
        description="Remove only the inventory entry when its host has no fresh heartbeat, retaining native state.",
    ),
    admin: str = Depends(verify_admin_access),
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> AdminSandboxDetail:
    """Remove a stopped or explicitly reviewed stale-host inventory entry."""
    return await _set_admin_archived(
        sandbox_id, payload, request, admin, store, archived=True, allow_stale_host=stale
    )


@router.post("/{sandbox_id}/restore", response_model=AdminSandboxDetail)
async def restore_admin_sandbox(
    sandbox_id: str,
    payload: AdminSandboxArchiveRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> AdminSandboxDetail:
    """Return a removed sandbox to inventory without changing its lifecycle."""
    return await _set_admin_archived(sandbox_id, payload, request, admin, store, archived=False)


_CHECKPOINT_RESTORE_REFUSALS = {
    "not_found": (404, "Sandbox not found."),
    "stale": (409, "The sandbox changed. Refresh its details before restoring it."),
    "not_lost": (409, "Only a lost sandbox can be restored from its checkpoint this way."),
    "deletion": (409, "The sandbox is being deleted or was deleted, so it cannot be restored."),
    "no_checkpoint": (409, "The sandbox has no checkpoint that a host could restore it from."),
    "no_session": (409, "None of the sandbox's chats can be continued, so nothing is restored."),
}


async def get_checkpoint_archives(
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> S3SandboxArchiveStore:
    """The bucket checkpoints are stored in, under the stored archive policy."""
    return await S3SandboxArchiveStore.for_deployment(require_store(store).host_pool)


async def _require_stored_checkpoint(
    archives: S3SandboxArchiveStore, point: LostRestorePoint
) -> None:
    """Refuse a restore from a checkpoint that S3 does not have, or that could not be checked."""
    if not archives.available:
        raise HTTPException(
            status_code=409,
            detail="Sandbox archives are disabled or not configured, and a restore needs them.",
        )
    try:
        await archives.verify_checkpoint(point.object_key, point.version_id, point.size_bytes)
    except SandboxArchiveMissing:
        raise HTTPException(
            status_code=409,
            detail="The checkpoint is no longer in the archive bucket, so the sandbox cannot be "
            "restored.",
        ) from None
    except SandboxArchiveVerificationError:
        raise HTTPException(
            status_code=409,
            detail="The stored checkpoint is not the one that was reported, so the sandbox "
            "cannot be restored.",
        ) from None
    except SandboxArchiveError:
        raise HTTPException(
            status_code=503,
            detail="S3 did not say whether the checkpoint is still stored. Check the archive "
            "bucket and its credentials, then try again.",
        ) from None


@router.post("/{sandbox_id}/restore-checkpoint", response_model=AdminSandboxDetail)
async def restore_admin_sandbox_checkpoint(
    sandbox_id: str,
    payload: AdminSandboxArchiveRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
    store: _AdminSandboxesStorage | None = Depends(get_storage),
    archives: S3SandboxArchiveStore = Depends(get_checkpoint_archives),
) -> AdminSandboxDetail:
    """Let a lost sandbox be restored again, while its checkpoint is still in S3."""
    storage = require_store(store)
    point = await storage.sandbox.lost_restore_point(sandbox_id=sandbox_id)
    if point is not None:
        await _require_stored_checkpoint(archives, point)
    # Without one the same call says why: not found, not lost, deleted or no checkpoint.
    result = await storage.sandbox.return_lost_to_checkpoint(
        sandbox_id=sandbox_id,
        checkpoint_id=point.checkpoint_id if point is not None else "",
        generation=payload.generation,
        container_id=payload.container_id,
        last_activity_at=payload.last_activity_at,
        actor_id=admin,
        admin_ip=get_client_ip(request),
    )
    if result != "accepted":
        status, message = _CHECKPOINT_RESTORE_REFUSALS[result]
        raise HTTPException(status_code=status, detail=message)
    detail = await storage.admin_sandboxes.detail(sandbox_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Sandbox not found.")
    return detail


@router.post("/{sandbox_id}/stop", response_model=AdminSandboxDetail, status_code=202)
async def stop_admin_sandbox(
    sandbox_id: str,
    payload: AdminSandboxStopRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> AdminSandboxDetail:
    """Request a fenced idle stop; the owning host confirms it asynchronously."""
    storage = require_store(store)
    current = await storage.admin_sandboxes.detail(sandbox_id)
    if current is not None:
        reviewed = AdminSandboxDetail.model_validate(current)
        sandbox = reviewed.sandbox
        if (
            sandbox.state == "running"
            and sandbox.generation == payload.generation
            and sandbox.container_id == payload.container_id
            and sandbox.last_activity_at == payload.last_activity_at
        ):
            # A terminal opened since the last heartbeat is not in its census: read the group's
            # current one before the database closes admission.
            error = await _refresh_terminal_activity(reviewed, storage)
            if error is not None:
                raise HTTPException(status_code=409, detail=error)
    result = await storage.sandbox.request_admin_stop(
        sandbox_id=sandbox_id,
        generation=payload.generation,
        container_id=payload.container_id,
        last_activity_at=payload.last_activity_at,
        actor_id=admin,
        admin_ip=get_client_ip(request),
    )
    if result == "activity_unknown":
        # The census is missing or too old: probe once more, then repeat every original stop
        # fence.
        current = await storage.admin_sandboxes.detail(sandbox_id)
        if current is not None:
            error = await _refresh_terminal_activity(
                AdminSandboxDetail.model_validate(current), storage
            )
            if error is not None:
                raise HTTPException(status_code=409, detail=error)
            result = await storage.sandbox.request_admin_stop(
                sandbox_id=sandbox_id,
                generation=payload.generation,
                container_id=payload.container_id,
                last_activity_at=payload.last_activity_at,
                actor_id=admin,
                admin_ip=get_client_ip(request),
            )
    errors = {
        "not_found": (404, "Sandbox not found."),
        "stale": (409, "Sandbox activity or container changed. Refresh before stopping it."),
        "not_running": (409, "Only a running sandbox can be stopped."),
        "busy": (409, "Sandbox has an active turn, operation, or snapshot. Wait until it is idle."),
        "terminals_open": (409, "Sandbox has open terminals. Close them before stopping it."),
        "activity_unknown": (
            409,
            "Current terminal activity is unavailable. Refresh and try again.",
        ),
    }
    if result != "accepted":
        status, message = errors[result]
        raise HTTPException(status_code=status, detail=message)
    detail = await storage.admin_sandboxes.detail(sandbox_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Sandbox not found.")
    return detail


@router.post("/{sandbox_id}/delete", response_model=AdminSandboxDetail, status_code=202)
async def delete_admin_sandbox(
    sandbox_id: str,
    payload: AdminSandboxDeleteRequest,
    request: Request,
    force: bool = Query(False),
    discard: bool = Query(False),
    admin: str = Depends(verify_admin_access),
    archive_available: bool = Depends(admin_sandbox_deletion_available),
    store: _AdminSandboxesStorage | None = Depends(get_storage),
) -> AdminSandboxDetail:
    """Queue deletion, with fail-closed recovery for a stale running or dead container."""
    if not archive_available and not discard:
        raise HTTPException(
            status_code=503,
            detail=(
                "Enable Sandbox archives in Admin Settings → Sandbox before deleting "
                "sandboxes with an archive."
            ),
        )
    storage = require_store(store)
    sandbox_manager_confirmed_stopped = False
    confirmed_docker_status: str | None = None
    if force:
        current = await storage.admin_sandboxes.detail(sandbox_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Sandbox not found.")
        reviewed = AdminSandboxDetail.model_validate(current)
        sandbox = reviewed.sandbox
        if (
            sandbox.generation != payload.generation
            or sandbox.container_id != payload.container_id
            or sandbox.last_activity_at != payload.last_activity_at
        ):
            raise HTTPException(
                status_code=409,
                detail="Sandbox activity or container changed. Refresh before deleting it.",
            )
        if sandbox.state == "running":
            confirmed_docker_status = await _confirm_force_delete_stopped(reviewed, storage)
            sandbox_manager_confirmed_stopped = True
        elif sandbox.state != "stopped":
            raise HTTPException(
                status_code=409,
                detail="Force deletion can only recover a sandbox still recorded as running.",
            )
    result = await storage.sandbox.request_admin_delete(
        sandbox_id=sandbox_id,
        generation=payload.generation,
        container_id=payload.container_id,
        last_activity_at=payload.last_activity_at,
        actor_id=admin,
        admin_ip=get_client_ip(request),
        sandbox_manager_confirmed_stopped=sandbox_manager_confirmed_stopped,
        confirmed_docker_status=confirmed_docker_status,
        discard=discard,
    )
    errors = {
        "not_found": (404, "Sandbox not found."),
        "stale": (409, "Sandbox activity or container changed. Refresh before deleting it."),
        "not_stopped": (
            409,
            "Stop the sandbox before deleting it."
            if discard
            else "Stop the sandbox before archiving it to S3 and deleting it.",
        ),
        "busy": (409, "Sandbox has an active turn, operation, or snapshot. Wait until it is idle."),
        "archiving": (
            409,
            "The sandbox is being archived to S3 now. Try again later: it can be deleted without "
            "an archive if this attempt fails.",
        ),
        "discarding": (
            409,
            "The sandbox is already being deleted without an archive. Refresh its details.",
        ),
        "no_container": (
            409,
            "The retained container identity is unavailable. Refresh details before deleting it.",
        ),
        "checkpoint_only": (
            409,
            "Only its S3 checkpoint is left of this sandbox, so there is no container to archive. "
            "Use Delete without archive.",
        ),
        "host_present": (
            409,
            "Only its checkpoint holds this sandbox, and its host is still in the pool. "
            "It can be deleted without its host once that host is removed or has been silent "
            f"for {SILENT_HOST_HANDOVER_SECONDS // 60} minutes. Until then, the next message "
            "to one of its chats restores it.",
        ),
        "restore_awaited": (
            409,
            "Its chats can still continue: their next message can restore this sandbox from its "
            "checkpoint. To delete the sandbox, first have its chats deleted. " + _CLOSED_ACCOUNTS,
        ),
        "turn_awaited": (
            409,
            "A message of one of its chats waits to run in this sandbox. To delete the sandbox, "
            "first have that message stopped or the chat deleted. " + _CLOSED_ACCOUNTS,
        ),
        "claimed": (
            409,
            "A host is claiming a turn of this sandbox to restore it. "
            "Refresh details: the sandbox may be restoring.",
        ),
    }
    if result != "accepted":
        status, message = errors[result]
        raise HTTPException(status_code=status, detail=message)
    detail = await storage.admin_sandboxes.detail(sandbox_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Sandbox not found.")
    return detail

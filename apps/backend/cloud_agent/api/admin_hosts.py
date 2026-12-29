"""Admin endpoints for the agent runner host pool.

Runners pull work, so nothing here moves a job: these endpoints change what the
next claim, or the host's next heartbeat, answers. A retained sandbox group stays
claimable only on its owning host.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    require_store,
    verify_admin_access,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.application.host_commands import HostCommandError, HostCommands, SandboxPlacement
from cloud_agent.application.host_pool_view import pool_snapshot
from cloud_agent.domain.host_pool import (
    ENROLL_TOKEN_TTL_S,
    HOST_DRAINING,
    HOST_ONLINE,
    ForceReason,
)
from cloud_agent.schemas.admin_hosts import (
    AcquireHostDrainFenceRequest,
    ListAgentRunnerHostsResponse,
    ReleaseHostDrainFenceRequest,
    SetActiveAgentRunnerHostRequest,
    SetHostSettingsRequest,
    SetHostSlotsRequest,
    SetRuntimeVersionRequest,
)
from cloud_agent.schemas.archive_settings import (
    SandboxArchiveSettingsResponse,
    SetSandboxArchiveSettingsRequest,
)
from cloud_agent.schemas.capacity_protocol import (
    DEFAULT_HISTORY_RANGE,
    HISTORY_RANGES,
    AgentHostCapacityHistoryResponse,
    history_point_grid,
)
from cloud_agent.schemas.hosts import IssueHostEnrollTokenRequest, IssueHostEnrollTokenResponse
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
    archive_bucket,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from cloud_agent.ports import (
        AuditRepository,
        HostCapacityRepository,
        HostPoolRepository,
    )


class _AdminHostsStorage(Protocol):
    """The capabilities this module's handlers reach the store for."""

    audit: AuditRepository
    host_capacity: HostCapacityRepository
    host_pool: HostPoolRepository


def _no_store(response: Response) -> None:
    """Keep an operator's live view of the pool out of every cache on the way."""
    response.headers["Cache-Control"] = "no-store"


# The guard is on the router, so a route added here cannot ship without one.
router = APIRouter(prefix="/admin", dependencies=[Depends(_no_store), Depends(verify_admin_access)])

_Result = TypeVar("_Result")


async def _apply(command: Awaitable[_Result]) -> _Result:
    """Translate a use-case refusal without coupling the use case to FastAPI."""
    try:
        return await command
    except HostCommandError as exc:
        if exc.code is not None:
            raise typed_error(exc.status, exc.code, str(exc)) from None
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


class _PoolChange:
    """One administrator's change to the pool: its store, and the row it leaves in the trail."""

    def __init__(
        self,
        request: Request,
        actor: str = Depends(verify_admin_access),
        store: _AdminHostsStorage | None = Depends(get_storage),
    ) -> None:
        self._request = request
        self._store = store
        self.actor = actor

    @property
    def pool(self) -> HostPoolRepository:
        """Read on use: a dependency's own 503 would come before the body's 422."""
        return require_store(self._store).host_pool

    @property
    def commands(self) -> HostCommands:
        return HostCommands(self.pool)

    async def record_change(self, action: str, details: dict[str, Any]) -> None:
        await log_admin_action(
            self._store, get_client_ip(self._request), action, details, actor_id=self.actor
        )


@router.get("/agent/runner-hosts", response_model=ListAgentRunnerHostsResponse)
async def list_agent_runner_hosts(
    store: _AdminHostsStorage | None = Depends(get_storage),
) -> ListAgentRunnerHostsResponse:
    """List every machine in the agent runner pool, and the pinned one."""
    return await pool_snapshot(require_store(store).host_pool)


@router.put("/agent/runner-hosts/active", response_model=ListAgentRunnerHostsResponse)
async def set_active_agent_runner_host(
    payload: SetActiveAgentRunnerHostRequest, change: _PoolChange = Depends()
) -> ListAgentRunnerHostsResponse:
    """Pin new chat placement to one host, or let any host materialize it.

    Running jobs finish where they are, and existing chats stay on their owning host.
    """
    previous = await _apply(SandboxPlacement(change.pool).set_active(payload.host))
    await change.record_change(
        "agent.runner_host.set_active", {"old_host": previous, "new_host": payload.host}
    )
    return await pool_snapshot(change.pool)


@router.put("/agent/runtime-versions", response_model=ListAgentRunnerHostsResponse)
async def set_agent_runtime_version(
    payload: SetRuntimeVersionRequest, change: _PoolChange = Depends()
) -> ListAgentRunnerHostsResponse:
    """Choose the agent CLI version new sandbox groups run for one runtime.

    A version no host offers is refused: the claim would silently run the default.
    """
    previous = await _apply(
        change.commands.runtime_version(runtime=payload.runtime, version=payload.version)
    )
    await change.record_change(
        "agent.runtime_version.set",
        {
            "runtime": payload.runtime,
            "old_version": previous.get(payload.runtime),
            "new_version": payload.version,
        },
    )
    return await pool_snapshot(change.pool)


@router.put("/agent/host-settings", response_model=ListAgentRunnerHostsResponse)
async def set_agent_host_settings(
    payload: SetHostSettingsRequest, change: _PoolChange = Depends()
) -> ListAgentRunnerHostsResponse:
    """Set or clear runtime settings for every server; each applies them from its next heartbeat."""
    previous = await _apply(change.commands.global_settings(payload.settings))
    await change.record_change(
        "agent.host_settings.set",
        {
            "changes": payload.settings,
            "old_values": {key: previous.get(key) for key in payload.settings},
        },
    )
    return await pool_snapshot(change.pool)


@router.get("/agent/sandbox-archive-settings", response_model=SandboxArchiveSettingsResponse)
async def get_sandbox_archive_settings(
    store: _AdminHostsStorage | None = Depends(get_storage),
) -> SandboxArchiveSettingsResponse:
    """Read the one database-backed archive policy shared by every host."""
    values = await require_store(store).host_pool.sandbox_archive_settings()
    return SandboxArchiveSettingsResponse.model_validate(values)


def _archive_audit_snapshot(values: dict[str, Any]) -> dict[str, bool | int | str]:
    """Keep a complete, non-secret policy snapshot in the admin audit row."""
    snapshot: dict[str, bool | int | str] = {
        key: values[key]
        for key in (
            "enabled",
            "s3_uri",
            "region",
            "kms_key_arn",
            "expected_bucket_owner",
            "max_archive_bytes",
            "multipart_threshold_bytes",
            "multipart_part_bytes",
            "checkpoints_enabled",
            "aws_secret_access_key_configured",
        )
    }
    return {**snapshot, "aws_access_key_id": values.get("aws_access_key_id") or ""}


@router.put("/agent/sandbox-archive-settings", response_model=SandboxArchiveSettingsResponse)
async def set_sandbox_archive_settings(
    payload: SetSandboxArchiveSettingsRequest, change: _PoolChange = Depends()
) -> SandboxArchiveSettingsResponse:
    """Atomically replace the archive policy; hosts apply it on their next beat.

    The bucket is set once: a change is refused (409, ``archive_bucket_locked``) while it
    holds a checkpoint or snapshot that may still be read. An omitted ``s3_uri`` keeps it.
    """
    previous = await change.pool.sandbox_archive_settings()
    settings = payload.model_dump(exclude={"revision"})
    if settings["s3_uri"] is None:
        settings["s3_uri"] = previous["s3_uri"]
    if (
        settings["aws_access_key_id"]
        and not settings["aws_secret_access_key"]
        and previous.get("aws_access_key_id") == settings["aws_access_key_id"]
        and previous.get("aws_secret_access_key")
    ):
        settings["aws_secret_access_key"] = previous["aws_secret_access_key"]
    try:
        checked = SandboxArchivePolicy(
            bucket=archive_bucket(settings["s3_uri"]),
            revision=payload.revision,
            **{key: value for key, value in settings.items() if key != "s3_uri"},
        )
        # Store the resolved switch, never "on" beside disabled archives.
        settings["checkpoints_enabled"] = checked.checkpoints_enabled
        updated = await change.pool.set_sandbox_archive_settings(
            expected_revision=payload.revision, settings=settings
        )
    except SandboxArchivePolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(
            status_code=409,
            detail="Sandbox archive settings changed since this page loaded; reload and retry.",
        )
    if updated.pop("_changed"):
        await change.record_change(
            "agent.sandbox_archive_settings.set",
            {
                "old_revision": previous["revision"],
                "new_revision": updated["revision"],
                "old_settings": _archive_audit_snapshot(previous),
                "new_settings": _archive_audit_snapshot(updated),
            },
        )
    updated.pop("aws_secret_access_key", None)
    return SandboxArchiveSettingsResponse.model_validate(updated)


@router.put("/agent/runner-hosts/{host}/settings", response_model=ListAgentRunnerHostsResponse)
async def set_agent_runner_host_settings(
    host: str, payload: SetHostSettingsRequest, change: _PoolChange = Depends()
) -> ListAgentRunnerHostsResponse:
    """Set or clear runtime settings for one server, over the global values."""
    previous = await _apply(change.commands.settings(host=host, changes=payload.settings))
    await change.record_change(
        "agent.runner_host.set_settings",
        {
            "host": host,
            "changes": payload.settings,
            "old_values": {key: previous.get(key) for key in payload.settings},
        },
    )
    return await pool_snapshot(change.pool)


@router.delete("/agent/runner-hosts/{host}", response_model=ListAgentRunnerHostsResponse)
async def forget_agent_runner_host(
    host: str, change: _PoolChange = Depends()
) -> ListAgentRunnerHostsResponse:
    """Drop a decommissioned host from the list; it needs a new token to register again.

    The active host is refused, or new-chat placement would be silently unpinned.
    """
    await _apply(change.commands.forget(host))
    await change.record_change("agent.runner_host.forget", {"host": host})
    return await pool_snapshot(change.pool)


@router.post("/agent/runner-hosts/enroll-token", response_model=IssueHostEnrollTokenResponse)
async def issue_host_enroll_token(
    payload: IssueHostEnrollTokenRequest, change: _PoolChange = Depends()
) -> IssueHostEnrollTokenResponse:
    """Mint a one-time token that lets one named machine join the pool.

    Shown here only. The caller names the host, not the machine that redeems the token:
    registration upserts, so a mistyped name would evict a live host.
    """
    token, issued = await _apply(
        change.commands.enroll_token(
            host=payload.host, ttl_seconds=ENROLL_TOKEN_TTL_S, actor=change.actor
        )
    )
    await change.record_change(
        "agent.runner_host.enroll_token_issued",
        {"host": payload.host, "expires_at": issued["expires_at"].isoformat()},
    )
    return IssueHostEnrollTokenResponse(
        enroll_token=token, host=payload.host, expires_at=issued["expires_at"]
    )


@router.post("/agent/runner-hosts/{host}/drain", response_model=ListAgentRunnerHostsResponse)
async def drain_agent_runner_host(
    host: str,
    payload: AcquireHostDrainFenceRequest | None = None,
    change: _PoolChange = Depends(),
) -> ListAgentRunnerHostsResponse:
    """Stop this host taking new work and let what it has finish.

    With a body, an automated deployment owns the drain through its fence token.
    """
    await _apply(
        change.commands.set_status(host=host, status=HOST_DRAINING)
        if payload is None
        else change.commands.acquire_drain_fence(
            host=host,
            expected_fence_token=payload.expected_fence_token,
            expected_fence_epoch=payload.expected_fence_epoch,
            fence_token=payload.fence_token,
        )
    )
    await change.record_change("agent.runner_host.drain", {"host": host})
    return await pool_snapshot(change.pool)


@router.post("/agent/runner-hosts/{host}/undrain", response_model=ListAgentRunnerHostsResponse)
async def undrain_agent_runner_host(
    host: str,
    payload: ReleaseHostDrainFenceRequest | None = None,
    force: bool = Query(False, description="Override an active deployment fence and clear it."),
    change: _PoolChange = Depends(),
) -> ListAgentRunnerHostsResponse:
    """Put a drained host back to work; with a body, by releasing its drain fence."""
    if payload is not None and force:
        raise HTTPException(
            status_code=400, detail="force cannot be combined with a fenced drain release."
        )
    await _apply(
        change.commands.set_status(host=host, status=HOST_ONLINE, force=force)
        if payload is None
        else change.commands.release_drain_fence(host=host, fence_token=payload.fence_token)
    )
    await change.record_change("agent.runner_host.undrain", {"host": host, "force": force})
    return await pool_snapshot(change.pool)


@router.post("/agent/runner-hosts/{host}/remove", response_model=ListAgentRunnerHostsResponse)
async def remove_agent_runner_host(
    host: str,
    force: bool = Query(
        False,
        description=(
            "End the host's running attempts at once, and let its environment runs fail, "
            "instead of waiting for them."
        ),
    ),
    reason: ForceReason | None = Query(
        None,
        description=(
            "Why `force` ends them: `gone` for a host that has not reported for 10 minutes, `now` "
            "while its removal is under way, `deployment` while a deployment holds it. 409 "
            "refuses it when that does not hold. Without a reason, one of the first two must."
        ),
    ),
    allow_unmoved: bool = Query(
        False,
        description="Leave sandboxes that cannot move on the host; otherwise 409 refuses it.",
    ),
    change: _PoolChange = Depends(),
) -> ListAgentRunnerHostsResponse:
    """Revoke this host's credential and take it out of the pool.

    Unforced, it first drains: idle sandboxes move to other hosts through their
    checkpoints, running turns and environment runs end, and the reaper then revokes it
    (``undrain`` cancels).
    Forced, its attempt and residency leases expire in the same transaction, since a
    removed machine could otherwise keep renewing them; a retained activation is marked
    LOST, not replayed. The row survives, disabled, for the attempts that name it.
    """
    deferred = await _apply(
        change.commands.remove(host=host, force=force, reason=reason, allow_unmoved=allow_unmoved)
    )
    await change.record_change(
        "agent.runner_host.remove",
        {
            "host": host,
            "force": force,
            "reason": reason if force else None,
            "allow_unmoved": allow_unmoved,
            "deferred": deferred,
        },
    )
    return await pool_snapshot(change.pool)


@router.put("/agent/runner-hosts/{host}/slots", response_model=ListAgentRunnerHostsResponse)
async def set_agent_runner_host_slots(
    host: str, payload: SetHostSlotsRequest, change: _PoolChange = Depends()
) -> ListAgentRunnerHostsResponse:
    """Ask one host to run this many turns at once; ``null`` returns it to its default.

    The claim admits against the lower of the requested and reported numbers, so lowering
    works at once and raising when the host confirms. Running turns are untouched.
    """
    before = await _apply(change.commands.slots(host=host, slots=payload.slots))
    await change.record_change(
        "agent.runner_host.set_slots",
        {
            "host": host,
            "old_slots": before.get("slots_desired"),
            "new_slots": payload.slots,
            "reported": before.get("slots_total"),
        },
    )
    return await pool_snapshot(change.pool)


@router.get(
    "/agent/runner-hosts/{host}/capacity-history",
    response_model=AgentHostCapacityHistoryResponse,
)
async def get_agent_runner_host_capacity_history(
    host: str,
    window: str = Query(
        DEFAULT_HISTORY_RANGE,
        alias="range",
        description="How far back to read: 1h, 6h or 24h.",
    ),
    store: _AdminHostsStorage | None = Depends(get_storage),
) -> AgentHostCapacityHistoryResponse:
    """Read one host's stored CPU and memory history, of its current epoch only.

    A minute nobody measured is an explicit null, never interpolated.
    """
    seconds = HISTORY_RANGES.get(window)
    if seconds is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unsupported range {window!r}. Use one of: {', '.join(sorted(HISTORY_RANGES))}."
            ),
        )
    history = await require_store(store).host_capacity.host_capacity_history(
        host=host, range_seconds=seconds
    )
    if history is None:
        raise HTTPException(status_code=404, detail=f"Unknown runner host: {host}")
    epoch = history["capacity_epoch"]
    return AgentHostCapacityHistoryResponse(
        host=host,
        capacity_epoch=None if epoch is None else str(epoch),
        since=history["since"],
        until=history["until"],
        observed_at=history["observed_at"],
        points=history_point_grid(
            rows=history["rows"], since=history["since"], until=history["until"]
        ),
    )

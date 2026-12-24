"""The two endpoints a host agent calls about itself: register and heartbeat.

Registration is unauthenticated except for the enrollment token, which is one-time,
short-lived, hashed at rest and names the host it may register.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Header, HTTPException

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api.deps import (
    HOST_KEY_RETRY_AFTER_SECONDS,
    bearer_token,
    credentials_unverifiable,
    get_storage,
    require_store,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.application.residency import residency_ttl_s
from cloud_agent.application.runtime_upgrades import configured_registry_url
from cloud_agent.application.sandbox_incidents import record_heartbeat_incidents
from cloud_agent.domain.host_pool import (
    HEARTBEAT_INTERVAL_S,
    hash_secret,
)
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    SandboxManagerUrlRefused,
    probe_error_for_host,
    probe_sandbox_manager,
    validate_sandbox_manager_url,
)
from cloud_agent.schemas.archive_settings import HostSandboxArchiveSettings
from cloud_agent.schemas.hosts import (
    HostHeartbeatRequest,
    HostHeartbeatResponse,
    HostRegisterRequest,
    HostRegisterResponse,
    ResidencyBeat,
    RetainedSandboxBeat,
    RetainedSandboxStop,
)
from cloud_agent.tokens import (
    InvalidHostToken,
    SigningKeyMissing,
    mint_host_token,
    parse_host_token,
)
from cloud_agent_shared.host_settings import merge_admin_values, reported_values
from cloud_agent_shared.sandbox_incidents import INCIDENTS_ACCEPTED

if TYPE_CHECKING:
    from cloud_agent.ports import (
        HostPoolRepository,
        ResidencyRepository,
        SandboxRepository,
    )
    from cloud_agent.ports.sandbox_incidents import SandboxIncidentRepository

logger = logging.getLogger(__name__)

#: Names this control-plane process. A host that sees it change sends a full beat: its
#: database may have been restored or failed over.
CONTROL_PLANE_INSTANCE = secrets.token_hex(8)


class _HostsStorage(Protocol):
    """The capabilities this module's handlers reach the store for."""

    host_pool: HostPoolRepository
    residency: ResidencyRepository
    sandbox: SandboxRepository
    sandbox_incidents: SandboxIncidentRepository


router = APIRouter(prefix="/v1/agent/host", tags=["agent-hosts"], route_class=HostBodyLimitRoute)


def _unauthorized(message: str) -> HTTPException:
    """The single refusal every host-credential failure produces."""
    return typed_error(401, "unauthorized", message)


async def authenticate_host(
    authorization: str | None = Header(None),
    store: _HostsStorage | None = Depends(get_storage),
) -> dict[str, Any]:
    """Resolve the host behind a host credential, or refuse.

    The signature proves this service minted the token; the hash comparison against the
    live row is what revocation acts on.
    """
    job_store = require_store(store)
    token = bearer_token(authorization)
    if not token:
        raise _unauthorized("Missing host credential.")
    try:
        claims = parse_host_token(token)
    except InvalidHostToken as exc:
        raise _unauthorized(f"Invalid host credential: {exc}") from exc
    except SigningKeyMissing as exc:
        # Not a 401, which a host takes as its removal: it keeps beating through a 503.
        raise credentials_unverifiable("host", retry_after=HOST_KEY_RETRY_AFTER_SECONDS) from exc
    host = await job_store.host_pool.authenticate_host(
        host=claims["host"], credential_hash=hash_secret(token)
    )
    if host is None:
        raise _unauthorized("This host credential is no longer valid.")
    # A heartbeat's capacity write re-checks the digest, against a concurrent re-enrollment.
    return {**host, "credential_hash": hash_secret(token)}


def _checked_sandbox_manager_url(url: str | None) -> str | None:
    """Refuse a sandbox manager address this deployment will not send its token to.

    The token is good for every sandbox manager in the pool. A 400 rather than dropped: the
    host would look enrolled and never serve a workspace.
    """
    try:
        return validate_sandbox_manager_url(url)
    except SandboxManagerUrlRefused as exc:
        raise typed_error(400, "invalid_sandbox_manager_url", str(exc)) from exc


@router.post("/register", response_model=HostRegisterResponse)
async def register_host(
    body: HostRegisterRequest,
    store: _HostsStorage | None = Depends(get_storage),
) -> HostRegisterResponse:
    """Spend a one-time enrollment token and receive a host credential.

    The host claims nothing until it heartbeats. A name other than the token's does not
    consume it, so a typo is retried.
    """
    job_store = require_store(store)
    # Everything retryable is validated before the one-time token is spent.
    sandbox_manager_url = _checked_sandbox_manager_url(body.sandbox_manager_url)
    # Also before: the key can be cleared at any moment. Only a stored hash makes it valid.
    try:
        credential = mint_host_token(host=body.name)
    except SigningKeyMissing as exc:
        raise credentials_unverifiable("host") from exc
    enrollment_token_hash = hash_secret(body.enroll_token)
    if not await job_store.host_pool.consume_enroll_token(
        token_hash=enrollment_token_hash, host=body.name
    ):
        # One answer for expired, spent, never issued and issued for another host.
        raise typed_error(
            401,
            "unauthorized",
            "This enrollment token is not valid for this host name. Issue a new one.",
        )
    try:
        host = await job_store.host_pool.register_host(
            host=body.name,
            credential_hash=hash_secret(credential),
            enrollment_token_hash=enrollment_token_hash,
            capabilities=body.capabilities,
            slots_total=body.slots_total,
            sandbox_manager_url=sandbox_manager_url,
            runner_version=body.runner_version,
            labels=dict(body.labels),
        )
    except StorageConflict as exc:
        if exc.code is ConflictCode.ENROLLMENT_TOKEN_REMOVED:
            raise typed_error(
                401, "unauthorized", "This enrollment token is no longer valid. Issue a new one."
            ) from exc
        if exc.code is ConflictCode.HOST_DRAIN_FENCED:
            raise typed_error(
                409,
                "host_drain_fenced",
                "This host is held by an automated deployment drain. "
                "The enrollment token was consumed; release the drain "
                "and issue a new token before retrying.",
            ) from exc
        if exc.code is not ConflictCode.RESOURCE_RETIRING:
            raise
        raise typed_error(
            409, "resource_retiring", "This resource is retiring; registration is closed."
        ) from exc
    return HostRegisterResponse(
        host=host["host"],
        credential=credential,
        status=host["status"],
        # Forced: enrolment is the one moment an operator is watching.
        sandbox_manager_error=await _probed_sandbox_manager_error(
            host["host"], body.sandbox_manager_url, force=True
        ),
    )


@router.post("/heartbeat", response_model=HostHeartbeatResponse)
async def heartbeat_host(
    body: HostHeartbeatRequest,
    host: dict[str, Any] = Depends(authenticate_host),
    store: _HostsStorage | None = Depends(get_storage),
) -> HostHeartbeatResponse:
    """Report liveness, and whatever about this machine has changed.

    Promotes ``enrolling`` and ``offline`` hosts to ``online``, never a ``draining`` one.
    """
    job_store = require_store(store)
    updated = await job_store.host_pool.record_host_heartbeat(
        host=host["host"],
        credential_hash=host["credential_hash"],
        capacity=None if body.capacity is None else body.capacity.model_dump(mode="json"),
        capacity_sample_age_ms=None if body.capacity is None else body.capacity.sample_age_ms,
        physical_host=body.physical_host,
        slots_total=body.slots_total,
        launch_error=body.launch_error,
        new_sandbox_error=body.new_sandbox_error,
        runner_version=body.runner_version,
        sandbox_manager_url=_checked_sandbox_manager_url(body.sandbox_manager_url),
        capabilities=body.capabilities,
        sandbox_runtime=body.sandbox_runtime,
        sandbox_image_digest=body.sandbox_image_digest,
        runtime_versions=body.runtime_versions,
        runtime_versions_available=body.runtime_versions_available,
        # Only known settings and finite numbers: JSON's Infinity is not one Postgres keeps.
        settings_applied=reported_values(body.settings_applied),
        settings_local=reported_values(body.settings_local),
        # Every beat states it, null included: a host that stopped confirming the policy must
        # not keep a confirmation it no longer makes.
        sandbox_archive_settings_applied_revision=body.sandbox_archive_settings_applied_revision,
        runtime_downloads=body.runtime_downloads,
        config_reports=body.config_reports,
    )
    if updated is None:
        # A forget, a removal or a re-enrollment landed mid-request, so nothing below may be
        # extended on this credential's word.
        raise _unauthorized("This host credential is no longer valid.")
    retained = await _reconcile_retained_groups(
        job_store, updated["host"], body.retained_sandboxes or []
    )
    return await _heartbeat_response(job_store, updated, body, retained)


@dataclass(frozen=True, slots=True)
class _RetainedGroupsBeat:
    """What a beat's retained groups changed, as its answer reports it."""

    residencies_lost: list[ResidencyBeat]
    stops: list[RetainedSandboxStop]
    checkpoints_held: list[str]
    incidents_stored: bool


async def _reconcile_retained_groups(
    store: _HostsStorage, host: str, retained_rows: list[RetainedSandboxBeat]
) -> _RetainedGroupsBeat:
    """Join the groups a beat reports with what the database holds about them.

    Docker is the lifecycle authority for retained containers, the database the scheduling
    and fencing one; absence is never deletion.
    """
    await store.sandbox.reconcile_thread_sandbox_observations(
        host=host,
        observations=[_sandbox_observation(retained) for retained in retained_rows],
    )
    checkpoints_held = await _record_checkpoints(store, host, retained_rows)
    incidents_stored = await record_heartbeat_incidents(
        store.sandbox_incidents, host, retained_rows
    )
    await _release_stopped_residencies(store, host, retained_rows)
    # A starting process has not proved itself live yet.
    live = [
        (member.thread_id, member.residency_generation)
        for retained in retained_rows
        if retained.running
        for member in retained.members
        if member.residency_generation > 0 and member.resident_state == "live"
    ]
    lost = await _extend_residencies(store, host, live, ttl_seconds=residency_ttl_s())
    return _RetainedGroupsBeat(
        residencies_lost=lost,
        stops=await _due_retained_stops(store, host, retained_rows),
        checkpoints_held=checkpoints_held,
        incidents_stored=incidents_stored,
    )


async def _heartbeat_response(
    store: _HostsStorage,
    updated: dict[str, Any],
    body: HostHeartbeatRequest,
    retained: _RetainedGroupsBeat,
) -> HostHeartbeatResponse:
    """The answer to a beat whose own work is done.

    Made of the policy the beat's own write read, under the same lock. A part that did not
    decode is read again here, which fails the answer only after the beat's own work is done.
    """
    policy = updated["runner_policy"]
    runtime_downloads = await _runtime_downloads(store, updated["host"], policy)
    host_settings = policy["host_settings"]
    if host_settings is None:
        host_settings = await store.host_pool.host_settings()
    archive = policy["sandbox_archive_settings"]
    if archive is None:
        archive = await store.host_pool.sandbox_archive_settings()
    return HostHeartbeatResponse(
        host=updated["host"],
        status=updated["status"],
        slots_total=updated["slots_total"],
        slots_used=updated["slots_used"],
        slots_desired=updated.get("slots_desired"),
        settings=merge_admin_values(host_settings, updated.get("settings_desired")),
        sandbox_archive_settings=HostSandboxArchiveSettings.model_validate(archive),
        runtime_downloads=runtime_downloads,
        runtime_registry_url=configured_registry_url(),
        residencies_lost=retained.residencies_lost,
        retained_sandboxes_stop=retained.stops,
        heartbeat_interval_seconds=HEARTBEAT_INTERVAL_S,
        # Rate-limited inside the probe, since a beat must not depend on a second service.
        sandbox_manager_error=await _probed_sandbox_manager_error(
            updated["host"], body.sandbox_manager_url
        ),
        incidents=INCIDENTS_ACCEPTED if retained.incidents_stored else None,
        checkpoints_held=retained.checkpoints_held,
        control_plane_instance=CONTROL_PLANE_INSTANCE,
    )


def _sandbox_observation(retained: RetainedSandboxBeat) -> dict[str, Any]:
    observation: dict[str, Any] = {
        "thread_id": retained.thread_id,
        "sandbox_id": retained.sandbox_id,
        "container_id": retained.container_id,
        "sandbox_generation": retained.generation,
        "running": retained.running,
        "activity_active": retained.activity_active,
        "idle_remaining_seconds": retained.idle_remaining_seconds,
        "members": [member.model_dump() for member in retained.members],
    }
    if retained.resource_usage is not None:
        observation["resource_usage"] = retained.resource_usage.model_dump(mode="json")
    if retained.terminal_count is not None:
        observation["terminal_count"] = retained.terminal_count
    checkpoint = retained.checkpoint
    if checkpoint is not None and (
        checkpoint.sandbox_id,
        checkpoint.generation,
        checkpoint.container_id,
    ) == (retained.sandbox_id, retained.generation, retained.container_id):
        # Which run of this very container the checkpoint ended.
        observation["checkpoint_id"] = checkpoint.checkpoint_id
        observation["checkpoint_start_seq"] = checkpoint.start_seq
    return observation


async def _extend_residencies(
    store: _HostsStorage,
    host: str,
    residencies: list[tuple[str, int]],
    *,
    ttl_seconds: float,
) -> list[ResidencyBeat]:
    """Extend these residencies together; return those lost, with the generation they had.

    The generation keeps a stale answer from killing a successor.
    """
    if not residencies:
        return []
    extended = await store.residency.heartbeat_residencies(
        residencies=residencies, host=host, ttl_seconds=ttl_seconds
    )
    return [
        ResidencyBeat(thread_id=thread_id, generation=generation)
        # Two groups of a beat may report the same residency.
        for thread_id, generation in dict.fromkeys(residencies)
        if (thread_id, generation) not in extended
    ]


async def _release_stopped_residencies(
    store: _HostsStorage, host: str, retained_rows: list[RetainedSandboxBeat]
) -> None:
    """Release the residencies of stopped groups and members, instead of renewing them forever.

    The database fences this against concurrent starts. One read finds those still open.
    """
    quiescent = [
        (retained, member)
        for retained in retained_rows
        for member in retained.members
        if member.residency_generation > 0
        and (not retained.running or member.resident_state in {"stopped", "lost"})
    ]
    if not quiescent:
        return
    still_open = await store.residency.open_shared_residencies(
        residencies=[
            (retained.sandbox_id, member.thread_id, member.residency_generation)
            for retained, member in quiescent
        ]
    )
    for retained, member in quiescent:
        if (retained.sandbox_id, member.thread_id, member.residency_generation) not in still_open:
            continue
        await store.residency.release_shared_residency_if_quiescent(
            thread_id=member.thread_id,
            generation=member.residency_generation,
            process_generation=member.process_generation,
            host=host,
            sandbox_id=retained.sandbox_id,
        )


async def _due_retained_stops(
    store: _HostsStorage, host: str, retained_rows: list[RetainedSandboxBeat]
) -> list[RetainedSandboxStop]:
    """The stop fence of every running group whose stop the database says is due."""
    running = [retained for retained in retained_rows if retained.running]
    answers = await store.sandbox.due_thread_sandbox_stops(
        host=host,
        observations=[
            {
                "thread_id": retained.thread_id,
                "sandbox_id": retained.sandbox_id,
                "container_id": retained.container_id,
                "sandbox_generation": retained.generation,
            }
            for retained in running
        ],
    )
    stops: list[RetainedSandboxStop] = []
    for retained, due in zip(running, answers, strict=True):
        if due is not None:
            # Fenced to the activation this beat reported idle; a newer one refuses the stop.
            stops.append(
                RetainedSandboxStop.model_validate(
                    {**due, "activation_generation": retained.activation_generation}
                )
            )
    return stops


async def _runtime_downloads(
    store: _HostsStorage, host: str, policy: dict[str, Any]
) -> list[dict[str, str]]:
    """The agent versions the host should hold, after any update this beat completes.

    The targets are read again after a switch, or when the beat's read did not decode.
    """
    targets = policy["runtime_download_targets"]
    switched = (
        []
        if policy["runtime_upgrade_waiting"] is False
        else await _switch_ready_runtime_upgrades(store, host)
    )
    if switched or targets is None:
        return await store.host_pool.runtime_download_targets()
    return list(targets)


async def _switch_ready_runtime_upgrades(store: _HostsStorage, host: str) -> list[str]:
    """Switch new chats to each update every online host holds; a failure costs only a delay."""
    try:
        switched = await store.host_pool.activate_ready_runtime_upgrades()
    except Exception:
        logger.warning(
            "agent runtime upgrade activation failed",
            extra={"event": "agent_runtime_upgrade_activation_failed", "host": host},
            exc_info=True,
        )
        return []
    for runtime in switched:
        logger.info(
            "agent runtime upgrade activated",
            extra={"event": "agent_runtime_upgrade_activated", "runtime": runtime},
        )
    return switched


async def _record_checkpoints(
    store: _HostsStorage, host: str, retained_rows: list[RetainedSandboxBeat]
) -> list[str]:
    """Record the new checkpoint receipts a beat carries; return those held from this host.

    Recording takes the compute fence and the group's lock, so one read first sets aside
    those already recorded. One whose group misses it as its restore point is not set aside:
    recording it again sets that. A receipt that could not be recorded is not held, so the host
    sends it again; a failure must not cost the host its liveness beat.
    """
    receipts = [
        (retained, retained.checkpoint)
        for retained in retained_rows
        if retained.checkpoint is not None
    ]
    if not receipts:
        return []
    try:
        recorded = await store.sandbox.recorded_sandbox_checkpoints(
            checkpoint_ids=[checkpoint.checkpoint_id for _, checkpoint in receipts]
        )
    except Exception:
        # Each is then offered again: recording one twice changes nothing.
        logger.warning(
            "sandbox checkpoint receipts could not be looked up",
            extra={"event": "sandbox_checkpoint_lookup_failed", "host": host},
            exc_info=True,
        )
        recorded = {}
    held: list[str] = []
    for retained, checkpoint in receipts:
        if checkpoint.checkpoint_id in recorded:
            if recorded[checkpoint.checkpoint_id] == host:
                held.append(checkpoint.checkpoint_id)
            continue
        try:
            if await store.sandbox.record_sandbox_checkpoint(
                host=host,
                thread_id=retained.thread_id,
                checkpoint=checkpoint.model_dump(mode="json"),
            ):
                held.append(checkpoint.checkpoint_id)
        except Exception:
            logger.warning(
                "sandbox checkpoint receipt could not be recorded",
                extra={
                    "event": "sandbox_checkpoint_record_failed",
                    "host": host,
                    "sandbox_id": retained.sandbox_id,
                },
                exc_info=True,
            )
    return held


async def _probed_sandbox_manager_error(
    host: str, sandbox_manager_url: str | None, *, force: bool = False
) -> str | None:
    """Probe the reported sandbox manager, log a failure, and tell the host it failed.

    The host chose the address, so it gets only a fixed reason: the dial's own error would
    tell it what this control plane can reach. Never refuses the host.
    """
    error = await probe_sandbox_manager(host, sandbox_manager_url, force=force)
    if error is not None:
        logger.warning(
            "agent_host_sandbox_manager_unreachable",
            extra={
                "event": "agent_host_sandbox_manager_unreachable",
                "host": host,
                "sandbox_manager_error": error,
            },
        )
    return probe_error_for_host(error)

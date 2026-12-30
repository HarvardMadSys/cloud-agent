"""Archive retained containers in S3 before permitting their exact deletion."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, TypedDict
from urllib.parse import urlparse

import httpx

from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.domain.sandbox_deletion import is_last_deletion_attempt
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_archive.sandbox_archive import (
    DELETION_ARCHIVE_PREFIX,
    ArchiveParts,
    S3SandboxArchiveStore,
    SandboxArchiveConfiguration,
    SandboxArchiveError,
    SandboxArchiveMissing,
    SandboxArchiveUnavailable,
    SandboxArchiveVerificationError,
    deletion_archive_key,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    sandbox_manager_configuration_error,
    sandbox_manager_for_host,
)
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_deletion import (
    ABORT_DELETION,
    DELETE_ARCHIVED,
    DISCARD_ABSENT,
    DISCARD_SANDBOX,
    PREPARE_ARCHIVE,
    READ_SANDBOX,
    SEND_ARCHIVE,
    ProvedState,
    SandboxAbsentDiscardRequest,
    SandboxArchiveCommitRequest,
    SandboxArchiveDiscardRequest,
    SandboxArchivePartRequest,
    SandboxArchivePrepareRequest,
    SandboxArchiveUploadRequest,
)
from cloud_agent_shared.log_context import bind
from cloud_agent_shared.sandbox_archive_settings import GIB, MAX_DELETION_ARCHIVE_BYTES

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine, Iterable

    from pydantic import BaseModel

    from cloud_agent.domain.sandbox_deletion import DeletionFailureDecision
    from cloud_agent.storage.assembly import Storage
    from cloud_agent_shared.contract.call import Call
    from cloud_agent_shared.contract.manager_deletion import SentParts

logger = get_logger(__name__)
#: Outlasts every step but the archive's packing and upload, which renew the claim. A request
#: whose worker was killed is taken up again this long after its last renewal.
CLAIM_TTL_SECONDS = 900
CLAIM_RENEWAL_SECONDS = 120.0
#: How long before its claim may have expired a packing or upload ends, when no renewal succeeds.
#: Dropping its S3 upload takes up to about a minute of that.
CLAIM_MARGIN_SECONDS = 120.0
#: The parts one host call sends: 1 GiB of the host's 16 MiB parts, which a host with 5 MB/s
#: sends before their signed requests expire. A slower host sends some, and the rest are signed
#: again.
PARTS_PER_CALL = 64
#: The pauses after calls in which S3 accepted no part, and after calls a host did not answer.
RETRY_PAUSES_SECONDS = (5.0, 15.0, 30.0)
POLL_SECONDS = 5.0
ATTEMPT_TELEMETRY_TIMEOUT_SECONDS = 0.25
#: Neither is urgent: the chats are already hidden.
DELETED_SESSIONS_SWEEP_SECONDS = 60.0
DELETED_SESSIONS_BATCH = 20
#: Who stops and deletes those sandboxes, in their history and audit rows.
DELETED_SESSIONS_ACTOR = "user-deletion-sweeper"


class _RequestFence(TypedDict):
    sandbox_id: str
    request_id: str
    claim_token: str
    generation: int


class _DeletionFence(_RequestFence):
    #: ``None`` for a sandbox that records no container, never an empty string.
    container_id: str | None


class _ContainerFence(_RequestFence):
    container_id: str


def _validate_receipt(receipt: BaseModel, expected: dict[str, Any]) -> None:
    """Refuse a host answer belonging to any other request or container."""
    if any(getattr(receipt, key) != value for key, value in expected.items()):
        raise ValueError("Sandbox archive receipt did not match the reviewed container.")


def _host_away_reason(host: dict[str, Any] | None) -> str:
    """Name the absent host a discard waits for, and what ends the wait.

    Empty while the host reports as usual: then it is a connection problem.
    """
    if host is None:
        return ""
    if not host.get("enrolled", True) and host.get("status") == "disabled":
        state, ends = "was removed from the pool", "if that host is enrolled again"
    else:
        beat = host.get("last_heartbeat_at")
        if beat is None or (datetime.now(UTC) - beat).total_seconds() <= FRESH_AFTER_SECONDS:
            return ""
        state, ends = "is offline", "when the host reconnects"
    if host.get("compute_node_id") is not None:
        ends += ", or without it once its provider confirms the machine is gone"
    return (
        f"The owning host {state}, and only it can remove the container: deletion finishes {ends}."
    )


_DISCARD_REFUSALS = {
    **dict.fromkeys(
        (401, 403),
        "The owning host rejected the sandbox manager credential. "
        "Check in Admin > Servers that its update has finished. If the server signing key "
        "was replaced, set the server up again.",
    ),
    404: "The owning host could not find the sandbox or deletion endpoint. "
    "Check its container inventory and sandbox manager version.",
    409: "The owning host refused deletion of the reviewed container. "
    "Confirm that the exact container is stopped and idle.",
    410: "The owning host could not recover the retained sandbox. "
    "Check the reviewed container on that host.",
    422: "The owning host rejected the deletion request. "
    "Check that its sandbox manager is up to date.",
    429: "The owning host's sandbox manager is busy.",
}


#: Why a host refused to end a sandbox that records no container. It answers these before it records
#: anything, so the request ends, and nothing was deleted.
_ABSENCE_REFUSALS = {
    404: "The owning host's sandbox manager is too old to rule out a container that is created "
    "later. Update that host.",
    409: "The owning host holds a container of this sandbox, or is creating one. "
    "Its next report adds the container here, unless the sandbox is cold: then a failed restore "
    "left the container. Remove it on that host and restart the host's sandbox manager, which "
    "counts the container until then.",
}


#: Why a host refused to pack a sandbox, by the status it answers.
_PACKING_REFUSALS = {
    413: "The sandbox is larger than an archive may be "
    f"({MAX_DELETION_ARCHIVE_BYTES // GIB} GiB), or takes its host over an hour to pack. "
    "It can only be deleted without an archive. ",
    507: "The owning host has too little free disk space to pack the sandbox. "
    "Free some on that host, or delete the sandbox without an archive. ",
}


def _discard_failure_reason(cause: BaseException, host: dict[str, Any] | None) -> str:
    """Classify sandbox manager failures without persisting their text or request URLs."""
    transport = cause.__cause__ if isinstance(cause, SandboxManagerError) else cause
    if isinstance(transport, httpx.TransportError) and (away := _host_away_reason(host)):
        return away
    if isinstance(transport, httpx.TimeoutException):
        return "The owning host's sandbox manager timed out before confirming removal."
    if isinstance(transport, httpx.TransportError):
        return "The owning host's sandbox manager could not be reached. Check its connectivity."
    if not isinstance(cause, SandboxManagerError):
        return ""
    if cause.status_code >= 500:
        return (
            "The owning host's sandbox manager failed while processing deletion. "
            "Check its sandbox manager logs."
        )
    return _DISCARD_REFUSALS.get(
        cause.status_code, "The owning host rejected the deletion request."
    )


def _deletion_failure_details(stage: str, cause: BaseException) -> tuple[str, int | None, str]:
    """Map a failure to bounded diagnostics without persisting provider text."""
    if isinstance(cause, SandboxManagerError):
        status = cause.status_code
        # 507: nothing is packed yet, and only an administrator can free the disk or do without
        # the archive.
        if status in {401, 403, 404, 409, 410, 413, 507}:
            return "sandbox_manager_precondition", status, "operator_action"
        if status in {408, 425, 429} or status >= 500:
            return "sandbox_manager_unavailable", status, "transient"
        retry_class = "permanent" if status in {400, 422} else "operator_action"
        return "sandbox_manager_rejected", status, retry_class
    if isinstance(cause, SandboxArchiveUnavailable):
        return "archive_not_configured", None, "operator_action"
    if isinstance(cause, SandboxArchiveVerificationError):
        return "archive_verification_failed", None, "operator_action"
    if isinstance(cause, SandboxArchiveError):
        return "archive_service_failed", None, "transient"
    if isinstance(cause, (asyncio.TimeoutError, httpx.TimeoutException)):
        return f"{stage}_timeout", None, "transient"
    if isinstance(cause, ValueError):
        return f"{stage}_rejected", None, "operator_action"
    return f"{stage}_failed", None, "transient"


def _verify_stopped_status(
    status: ProvedState, expected: dict[str, Any], *, request_id: str
) -> None:
    """Require live host proof that this exact container is stopped or dead, and idle.

    An earlier attempt at the same request may have left the host holding the sandbox for it.
    """
    identity = {
        "thread_id": expected["thread_id"],
        "origin_thread_id": expected["thread_id"],
        "sandbox_id": expected["sandbox_id"],
        "generation": expected["generation"],
        "container_id": expected["container_id"],
    }
    if any(getattr(status, key) != value for key, value in identity.items()):
        raise ValueError("The owning host reported a different sandbox identity.")
    if status.running is not False or status.docker_status not in {"stopped", "dead"}:
        raise ValueError("The owning host did not prove that the sandbox is stopped.")
    if (
        status.terminal_count != 0
        or status.operation_count != 0
        or status.busy is not False
        or (status.group_busy is not False and status.archive_request_id != request_id)
        or status.snapshotting is not False
    ):
        raise ValueError("The owning host reports active sandbox work.")


@dataclass
class _Attempt:
    """One claimed deletion request, and how far this attempt at it got."""

    store: Storage
    claim: dict[str, Any]
    fence: _DeletionFence
    correlation_id: str | None
    #: The event loop's time just before the request was claimed.
    claimed_at: float
    stage: str = "sandbox_manager_resolution"
    request_phase: str = "resolve_sandbox_manager"
    cleanup_outcome: str = "not_required"
    sandbox_manager: SandboxManagerClient | None = None
    payload: SandboxArchivePrepareRequest | None = None
    host: dict[str, Any] | None = None
    configuration_error: str | None = None
    archives: S3SandboxArchiveStore | None = None
    #: An earlier attempt may have had the host pack the sandbox. The host then holds the sandbox
    #: and its archive until the request is committed or aborted.
    retried: bool = False
    #: By this attempt.
    prepare_started: bool = False
    #: By this attempt or an earlier one.
    archive_verified: bool = False

    @classmethod
    def claimed(cls, store: Storage, claim: dict[str, Any], *, claimed_at: float) -> _Attempt:
        """Start an attempt at the request this worker just claimed."""
        correlation_id = claim.get("deletion_attempt_correlation_id")
        # The attempts' own count may be missing; the other one starts again on a resumption.
        attempts = max(
            int(claim.get("deletion_attempt_number") or 1),
            int(claim.get("deletion_retry_count") or 1),
        )
        return cls(
            store=store,
            claim=claim,
            fence={
                "sandbox_id": str(claim["id"]),
                "request_id": str(claim["deletion_request_id"]),
                "claim_token": str(claim["deletion_claim_token"]),
                "generation": int(claim["generation"]),
                "container_id": claim["container_id"],
            },
            correlation_id=str(correlation_id) if correlation_id is not None else None,
            claimed_at=claimed_at,
            retried=attempts > 1,
            archive_verified=claim["deletion_state"] == "archived",
        )

    @property
    def discarding(self) -> bool:
        """Whether the request removes the container without an archive."""
        return bool(self.claim.get("deletion_discard"))

    @property
    def uncontained(self) -> bool:
        """Whether the sandbox records no container, so that there is none to name."""
        return self.fence["container_id"] is None

    def container_fence(self) -> _ContainerFence:
        """The fence of a request that names a container, as an archive must."""
        container_id = self.fence["container_id"]
        if not container_id:
            raise ValueError("A sandbox without a container has nothing to archive.")
        return {**self.fence, "container_id": container_id}

    @property
    def cleaning(self) -> bool:
        """Whether an earlier attempt's abort may still run on the host."""
        return bool(self.claim.get("deletion_cleanup_required"))

    @property
    def last(self) -> bool:
        """Whether the request gets no automatic attempt after this one."""
        started_at = self.claim.get("deletion_retry_started_at")
        return started_at is not None and is_last_deletion_attempt(
            retry_count=int(self.claim["deletion_retry_count"]),
            retry_started_at=started_at,
            now=datetime.now(UTC),
        )

    def archive_payload(self, archive_key: str) -> SandboxArchivePrepareRequest:
        """What names the request and its archive to the host, in every phase."""
        return SandboxArchivePrepareRequest.model_construct(
            request_id=self.fence["request_id"],
            generation=self.fence["generation"],
            expected_container_id=self.fence["container_id"],
            archive_key=archive_key,
        )

    async def reach(self, stage: str) -> None:
        """Note the stage this attempt has reached, in its telemetry too."""
        self.stage = stage
        await self.record()

    async def record(self, sandbox_manager_status: int | None = None) -> None:
        """Write the attempt's telemetry."""
        if self.correlation_id is not None:
            await self._write_telemetry(
                self.store.sandbox.update_admin_sandbox_deletion_attempt_stage(
                    correlation_id=self.correlation_id,
                    stage=self.stage,
                    sandbox_manager_status=sandbox_manager_status,
                    cleanup_outcome=self.cleanup_outcome,
                ),
                "Sandbox deletion attempt telemetry update failed",
            )

    async def lease_expired(
        self, failure_code: str, sandbox_manager_status: int | None, retry_class: str
    ) -> None:
        """Close the telemetry of an attempt whose failure lost its claim."""
        if self.correlation_id is not None:
            await self._write_telemetry(
                self.store.sandbox.finish_admin_sandbox_deletion_attempt(
                    correlation_id=self.correlation_id,
                    failure_code=failure_code,
                    sandbox_manager_status=sandbox_manager_status,
                    retry_class=retry_class,
                    cleanup_outcome=self.cleanup_outcome,
                ),
                "Sandbox deletion attempt result could not be recorded",
            )

    async def _write_telemetry(self, write: Awaitable[Any], failure: str) -> None:
        """Bounded and never raised: telemetry does not gate deletion."""
        try:
            await asyncio.wait_for(write, timeout=ATTEMPT_TELEMETRY_TIMEOUT_SECONDS)
        except Exception:
            logger.warning(failure, extra={"correlation_id": self.correlation_id})


async def delete_one_archived_sandbox(
    store: Storage, *, packing: bool | None = None, claimed: Callable[[], object] | None = None
) -> bool:
    """Process one fenced request, retaining archives across interrupted deletion.

    The archive's receipt commits before the host may remove the container. From
    then on an error keeps admission blocked and retries the same deletion.
    ``packing`` picks only a request whose sandbox has yet to be packed and sent,
    or only one that needs neither. ``claimed`` is called once a request was found:
    what follows can take hours.
    """
    if not packing and await store.sandbox.recover_reclaimed_admin_sandbox_discard(
        reclaimed_quiet_seconds=RECLAIMED_QUIET_SECONDS
    ):
        return True
    claimed_at = asyncio.get_running_loop().time()
    claim = await store.sandbox.claim_due_admin_sandbox_deletion(
        ttl_seconds=CLAIM_TTL_SECONDS, packing=packing
    )
    if claim is None:
        return False
    if claimed is not None:
        claimed()
    attempt = _Attempt.claimed(store, claim, claimed_at=claimed_at)
    with bind(sandbox_id=claim.get("id")):
        await attempt.reach(attempt.stage)
        try:
            if attempt.discarding:
                await _discard(attempt)
            else:
                await _archive_and_delete(attempt)
        except BaseException as cause:
            await _record_failure(attempt, cause)
            if not isinstance(cause, Exception):
                raise
    return True


async def _discard(attempt: _Attempt) -> None:
    """Remove the container without an archive, as its request asks."""
    store, claim, fence = attempt.store, attempt.claim, attempt.fence
    host = attempt.host = await store.host_pool.get_host(host=str(claim["host"]))
    if host is not None and host.get("compute_node_id") is not None:
        attempt.request_phase = "complete_reclaimed_discard"
        if await store.sandbox.complete_admin_sandbox_discard(
            **fence,
            attempt_correlation_id=attempt.correlation_id,
            reclaimed_quiet_seconds=RECLAIMED_QUIET_SECONDS,
        ):
            # Its provider reclaimed the machine, and the container with it.
            return
        attempt.request_phase = "resolve_sandbox_manager"
    sandbox_manager = attempt.sandbox_manager = (
        sandbox_manager_for_host(host) if host is not None else None
    )
    if sandbox_manager is None:
        attempt.configuration_error = sandbox_manager_configuration_error(host)
        raise ValueError("The owning sandbox manager is unavailable.")
    if attempt.uncontained:
        await _discard_absent(attempt, sandbox_manager)
        return
    discard = SandboxArchiveDiscardRequest.model_construct(
        request_id=fence["request_id"],
        generation=fence["generation"],
        expected_container_id=fence["container_id"],
        sandbox_id=fence["sandbox_id"],
    )
    attempt.request_phase = "discard"
    await attempt.reach("discard_container_removal")
    deleted = await _read(
        sandbox_manager, DISCARD_SANDBOX, discard, thread_id=str(claim["origin_thread_id"])
    )
    attempt.request_phase = "validate_discard_receipt"
    await attempt.reach("discard_receipt_validation")
    _validate_receipt(
        deleted,
        {
            "request_id": fence["request_id"],
            "container_id": fence["container_id"],
        },
    )
    if not deleted.deleted:
        raise ValueError("The host did not confirm container deletion.")
    if deleted.upload_ids:
        # The request began as one for an archive.
        archives = await S3SandboxArchiveStore.for_deployment(store.host_pool)
        if archives.available:
            key = archives.key_for(fence["sandbox_id"], fence["request_id"])
            await _abort_uploads(archives, key, deleted.upload_ids)
    attempt.request_phase = "complete_discard"
    await attempt.reach("database_finalization")
    completed = await store.sandbox.complete_admin_sandbox_discard(
        **fence, attempt_correlation_id=attempt.correlation_id
    )
    if not completed:
        raise ValueError("Container deletion lost its durable request fence.")


async def _discard_absent(attempt: _Attempt, sandbox_manager: SandboxManagerClient) -> None:
    """End a sandbox that records no container, once its host proves that it holds none.

    The host also records that it must not create one later. Only then is the request complete.
    """
    fence = attempt.fence
    named = SandboxAbsentDiscardRequest.model_construct(
        request_id=fence["request_id"],
        sandbox_id=fence["sandbox_id"],
        generation=fence["generation"],
    )
    attempt.request_phase = "discard_absent"
    await attempt.reach("discard_container_removal")
    receipt = await _read(
        sandbox_manager,
        DISCARD_ABSENT,
        named,
        thread_id=str(attempt.claim["origin_thread_id"]),
    )
    attempt.request_phase = "validate_discard_receipt"
    await attempt.reach("discard_receipt_validation")
    _validate_receipt(receipt, named.model_dump())
    if not receipt.absent:
        raise ValueError("The host did not prove that it holds no container.")
    attempt.request_phase = "complete_discard"
    await attempt.reach("database_finalization")
    if not await attempt.store.sandbox.complete_admin_sandbox_discard(
        **fence, attempt_correlation_id=attempt.correlation_id
    ):
        raise ValueError("Sandbox deletion lost its durable request fence.")


async def _archive_and_delete(attempt: _Attempt) -> None:
    """Archive the container to S3, verify and record the archive, then delete it."""
    store, claim, fence = attempt.store, attempt.claim, attempt.container_fence()
    host = attempt.host = await store.host_pool.get_host(host=str(claim["host"]))
    sandbox_manager = attempt.sandbox_manager = (
        sandbox_manager_for_host(host) if host is not None else None
    )
    if sandbox_manager is None:
        raise SandboxManagerError(503, "The owning sandbox manager is unavailable.")
    thread_id = str(claim["origin_thread_id"])
    archives = attempt.archives = await S3SandboxArchiveStore.for_deployment(store.host_pool)
    if attempt.cleaning:
        attempt.payload = attempt.archive_payload(str(claim["deletion_cleanup_archive_key"]))
        # A timed-out abort may still run on the host: no export before it is acknowledged.
        attempt.cleanup_outcome = "pending"
        await attempt.reach("cleanup_abort")
        raise ValueError("Sandbox archive cleanup is waiting for the host.")
    if not archives.available:
        # The host may hold what an earlier attempt had it pack, under the key it was given.
        attempt.payload = attempt.archive_payload(
            deletion_archive_key(
                fence["sandbox_id"], fence["request_id"], prefix=DELETION_ARCHIVE_PREFIX
            )
        )
        raise ValueError("Sandbox archives are not enabled.")
    verified = claim["deletion_state"] == "archived"
    archive_location = claim.get("deletion_archive_key") if verified else None
    key = (
        urlparse(str(archive_location)).path.lstrip("/")
        if archive_location
        else archives.key_for(fence["sandbox_id"], fence["request_id"])
    )
    payload = attempt.payload = attempt.archive_payload(key)
    expected = {
        "request_id": fence["request_id"],
        "container_id": fence["container_id"],
        "archive_key": key,
    }
    composite_sha256: str | None
    if verified:
        sha256 = str(claim["deletion_sha256"])
        size_bytes = int(claim["deletion_size_bytes"])
        composite_sha256 = claim.get("deletion_composite_sha256")
    else:
        archive = await _while_claimed(
            attempt,
            _upload_archive(
                attempt,
                sandbox_manager,
                archives,
                thread_id=thread_id,
                key=key,
                payload=payload,
                expected=expected,
            ),
        )
        sha256, size_bytes = archive.sha256, archive.size_bytes
        composite_sha256 = archive.composite_sha256
    await attempt.reach("archive_verification")
    receipt = await archives.verify_archive(
        str(archive_location or key), sha256, size_bytes, composite_sha256
    )
    attempt.archive_verified = True
    if not verified:
        await attempt.reach("durable_receipt")
        recorded = await store.sandbox.record_admin_sandbox_archive(
            **fence,
            archive_key=receipt.archive_uri,
            sha256=sha256,
            size_bytes=size_bytes,
            archive_version_id=receipt.version_id,
            composite_sha256=composite_sha256,
        )
        if not recorded:
            raise ValueError("The sandbox archive lost its durable request fence.")
    await attempt.reach("container_removal")
    deleted = await _read(
        sandbox_manager,
        DELETE_ARCHIVED,
        SandboxArchiveCommitRequest.model_construct(
            **payload.model_dump(), sha256=sha256, size_bytes=size_bytes
        ),
        thread_id=thread_id,
    )
    _validate_receipt(deleted, {**expected, "sha256": sha256, "size_bytes": size_bytes})
    if not deleted.deleted:
        raise ValueError("The host did not confirm container deletion.")
    await attempt.reach("database_finalization")
    completed = await store.sandbox.complete_admin_sandbox_deletion(
        **fence, attempt_correlation_id=attempt.correlation_id
    )
    if not completed:
        raise ValueError("Container deletion lost its durable request fence.")


async def _while_claimed(
    attempt: _Attempt, work: Coroutine[Any, Any, ArchiveParts]
) -> ArchiveParts:
    """Run ``work``, which may take hours, renewing the request's claim until it ends.

    A lost claim cancels it: another worker has the request. So does one that may expire because
    no renewal succeeds, before another worker can take the request.
    """
    loop = asyncio.get_running_loop()
    ends_at = attempt.claimed_at + CLAIM_TTL_SECONDS - CLAIM_MARGIN_SECONDS
    task = asyncio.create_task(work)
    try:
        while not (
            await asyncio.wait(
                {task}, timeout=min(CLAIM_RENEWAL_SECONDS, max(0.0, ends_at - loop.time()))
            )
        )[0]:
            asked_at = loop.time()
            if asked_at >= ends_at:
                raise TimeoutError("The sandbox deletion claim could not be renewed.")
            try:
                async with asyncio.timeout_at(min(asked_at + CLAIM_RENEWAL_SECONDS, ends_at)):
                    owned = await attempt.store.sandbox.renew_admin_sandbox_deletion_claim(
                        **attempt.fence, ttl_seconds=CLAIM_TTL_SECONDS
                    )
            except Exception:
                # The claim outlasts several failed renewals.
                logger.warning("Sandbox deletion claim could not be renewed")
                continue
            if not owned:
                raise ValueError("Sandbox deletion lost its claim.")
            ends_at = asked_at + CLAIM_TTL_SECONDS - CLAIM_MARGIN_SECONDS
    finally:
        task.cancel()
        await asyncio.wait({task})
    return task.result()


async def _read[Answer: BaseModel](
    sandbox_manager: SandboxManagerClient,
    call: Call[Any, Answer],
    request: BaseModel,
    *,
    thread_id: str,
) -> Answer:
    """Send a step of a deletion, and read the host's answer.

    Raises:
        ValueError: The host answered, and not what the step declares. The same request would be
            answered the same way, so this is no host that is away.
    """
    try:
        return await sandbox_manager.send(call, request, thread_id=thread_id)
    except SandboxManagerError as exc:
        if exc.unreadable:
            raise ValueError("The owning host's answer could not be read.") from None
        raise


async def _answered[Answer](call: Callable[[], Awaitable[Answer]]) -> Answer:
    """Make a host call, again when the connection broke before its answer.

    The host keeps each phase it finished and joins one it still runs, so asking again is safe.
    """
    for pause in RETRY_PAUSES_SECONDS:
        try:
            return await call()
        except SandboxManagerError as exc:
            if exc.answered or isinstance(exc.__cause__, httpx.TimeoutException):
                raise
        await asyncio.sleep(pause)
    return await call()


async def _upload_archive(
    attempt: _Attempt,
    sandbox_manager: SandboxManagerClient,
    archives: S3SandboxArchiveStore,
    *,
    thread_id: str,
    key: str,
    payload: SandboxArchivePrepareRequest,
    expected: dict[str, Any],
) -> ArchiveParts:
    """Have the host pack the stopped container and upload it; answer what it packed."""
    fence = attempt.fence
    await attempt.reach("stop_verification")
    status = await sandbox_manager.send(
        READ_SANDBOX, NoFields(), reading=ProvedState, thread_id=thread_id
    )
    _verify_stopped_status(
        status,
        {
            "thread_id": thread_id,
            "sandbox_id": fence["sandbox_id"],
            "generation": fence["generation"],
            "container_id": fence["container_id"],
        },
        request_id=fence["request_id"],
    )
    attempt.prepare_started = True
    await attempt.reach("archive_prepare")
    prepared = await _answered(
        lambda: _read(sandbox_manager, PREPARE_ARCHIVE, payload, thread_id=thread_id)
    )
    _validate_receipt(prepared, expected)
    archive = ArchiveParts.from_receipt(prepared.model_dump())
    await attempt.reach("upload_authorization")
    await _abort_uploads(archives, key, prepared.upload_ids)
    with contextlib.suppress(SandboxArchiveMissing):
        # An earlier attempt may have stored it, and ended before that was recorded.
        await archives.verify_archive(
            key, archive.sha256, archive.size_bytes, archive.composite_sha256
        )
        return archive
    upload_id = await archives.start_upload(key)
    await attempt.reach("archive_upload")
    try:
        etags = await _send_parts(
            sandbox_manager,
            archives,
            archive,
            thread_id=thread_id,
            upload_id=upload_id,
            payload=payload,
            expected=expected,
        )
        await archives.complete_upload(key, upload_id, archive, etags)
    except BaseException:
        await archives.abort_upload(key, upload_id)
        raise
    return archive


async def _abort_uploads(
    archives: S3SandboxArchiveStore, key: str, upload_ids: Iterable[str | None]
) -> None:
    """Drop the S3 uploads a host answered it sent parts to, of which it now sends none.

    Whoever began one dropped it when it failed, but perhaps before the host's last parts arrived.
    """
    for upload_id in upload_ids:
        if upload_id is None:
            logger.warning(
                "agent_sandbox_upload_unreadable",
                extra={"event": "agent_sandbox_upload_unreadable", "archive_key": key},
            )
            continue
        await archives.abort_upload(key, upload_id)


async def _send_parts(
    sandbox_manager: SandboxManagerClient,
    archives: S3SandboxArchiveStore,
    archive: ArchiveParts,
    *,
    thread_id: str,
    upload_id: str,
    payload: SandboxArchivePrepareRequest,
    expected: dict[str, Any],
) -> dict[int, str]:
    """Have the host send every part, some in each call; answer S3's ETag of each.

    A part left out of an answer is signed again: S3 refused it, or its request was about to expire.
    """
    receipt = {"sha256": archive.sha256, "size_bytes": archive.size_bytes}
    etags: dict[int, str] = {}

    async def send(numbers: list[int]) -> SentParts:
        parts = await archives.sign_parts(payload.archive_key, upload_id, archive, numbers)
        signed = SandboxArchiveUploadRequest.model_construct(
            **payload.model_dump(),
            sha256=archive.sha256,
            size_bytes=archive.size_bytes,
            upload_id=upload_id,
            parts=[SandboxArchivePartRequest.model_construct(**part) for part in parts],
        )
        return await _read(sandbox_manager, SEND_ARCHIVE, signed, thread_id=thread_id)

    pauses = iter(RETRY_PAUSES_SECONDS)
    while missing := [
        number for number in range(1, len(archive.part_sha256s) + 1) if number not in etags
    ]:
        numbers = missing[:PARTS_PER_CALL]
        answer = await _answered(partial(send, numbers))
        _validate_receipt(answer, {**expected, **receipt})
        accepted = {part.number: part.etag for part in answer.parts if part.number in numbers}
        etags |= accepted
        if accepted:
            pauses = iter(RETRY_PAUSES_SECONDS)
        elif (pause := next(pauses, None)) is not None:
            await asyncio.sleep(pause)
        else:
            raise SandboxArchiveError("S3 accepted none of the archive's parts.")
    return etags


async def _abort_host(
    attempt: _Attempt,
    sandbox_manager: SandboxManagerClient,
    payload: SandboxArchivePrepareRequest,
    sandbox_manager_status: int | None,
) -> bool:
    """Have the host drop what it holds for the request; answer whether it confirmed that.

    ``sandbox_manager_status`` is what the host answered when the attempt failed.
    """
    fence = attempt.fence
    # An expired claimant must not abort a newer worker's operation.
    if not await attempt.store.sandbox.renew_admin_sandbox_deletion_claim(
        **fence,
        ttl_seconds=300,
        for_cleanup=True,
        cleanup_archive_key=payload.archive_key,
        cleanup_status=sandbox_manager_status,
    ):
        return False
    aborted = await sandbox_manager.send(
        ABORT_DELETION, payload, thread_id=str(attempt.claim["origin_thread_id"])
    )
    _validate_receipt(
        aborted,
        {
            "request_id": fence["request_id"],
            "container_id": fence["container_id"],
            "archive_key": payload.archive_key,
        },
    )
    if not aborted.aborted:
        return False
    if attempt.archives is not None and attempt.archives.available:
        await _abort_uploads(attempt.archives, payload.archive_key, aborted.upload_ids)
    return True


async def _released(
    attempt: _Attempt, cause: BaseException, retry_class: str, sandbox_manager_status: int | None
) -> bool:
    """Whether the request can end here, because its host holds nothing for it.

    While another attempt follows, the host keeps the archive it packed, and that attempt goes on
    with it. So it does when the control plane shuts down, which aborts nothing, and when the last
    attempt ended because the host did not answer: an administrator can then resume the request.
    Once an abort was asked for, a resumed request only repeats it, and then fails.
    """
    if attempt.uncontained:
        # The host refused, and did so before it recorded anything. An answer that was lost may
        # have been a completion, so that request goes on.
        return (
            isinstance(cause, SandboxManagerError)
            and cause.answered
            and cause.status_code in {401, 403, 404, 409, 422}
        )
    if attempt.discarding or attempt.archive_verified:
        return False
    final = retry_class != "transient"
    if not (attempt.prepare_started or attempt.retried or attempt.cleaning):
        # Release a permanent precondition for operator review.
        return final
    # Not every 503: the host also answers one, such as for an export that keeps failing.
    unanswered = isinstance(cause, SandboxManagerError) and (
        not cause.answered or cause.status_code in {502, 504}
    )
    gives_up = attempt.prepare_started and attempt.last and not unanswered
    ends = final or attempt.cleaning or gives_up
    if (
        not isinstance(cause, Exception)
        or not ends
        or attempt.sandbox_manager is None
        or attempt.payload is None
    ):
        return False
    attempt.cleanup_outcome = "pending"
    await attempt.record(sandbox_manager_status)
    acknowledged = False
    with contextlib.suppress(Exception):
        acknowledged = await _abort_host(
            attempt, attempt.sandbox_manager, attempt.payload, sandbox_manager_status
        )
    attempt.cleanup_outcome = "acknowledged" if acknowledged else "unconfirmed"
    await attempt.record(sandbox_manager_status)
    return acknowledged


async def _record_failure(attempt: _Attempt, cause: BaseException) -> None:
    """Decide whether to retry, abort what the host started if not, and record why.

    Upload URLs are credentials: persist or log no SDK or HTTP error's text.
    """
    store, claim, fence = attempt.store, attempt.claim, attempt.fence
    correlation_id = attempt.correlation_id
    failure_stage = attempt.stage
    failure_code, sandbox_manager_status, retry_class = _deletion_failure_details(
        failure_stage, cause
    )
    await attempt.record(sandbox_manager_status)
    # A discard may already have removed the container: retry that exact request.
    retain_pending = not await _released(attempt, cause, retry_class, sandbox_manager_status)
    if attempt.uncontained:
        reason = (
            _ABSENCE_REFUSALS.get(cause.status_code, "")
            if isinstance(cause, SandboxManagerError)
            else ""
        ) or (attempt.configuration_error or _discard_failure_reason(cause, attempt.host))
        error = (
            "The owning host has not confirmed that it holds no container of this sandbox. "
            + (f"{reason} " if reason else "")
            + (
                "Deletion will be retried."
                if retain_pending
                else "Refresh details before deleting it."
            )
        )
    elif attempt.discarding:
        reason = attempt.configuration_error or _discard_failure_reason(cause, attempt.host)
        error = (
            "Container removal without an archive could not be confirmed. "
            + (f"{reason} " if reason else "")
            + "Deletion will be retried."
        )
    else:
        refusal = (
            _PACKING_REFUSALS.get(cause.status_code, "")
            if isinstance(cause, SandboxManagerError)
            else ""
        )
        error = f"S3 archive or sandbox deletion could not complete. {refusal}" + (
            "The verified archive is retained; deletion will be retried."
            if attempt.archive_verified
            else (
                "The container is retained; deletion will be retried."
                if retain_pending
                else "The container has not been deleted. Refresh details before retrying."
            )
        )
    failure_decision: DeletionFailureDecision | None = None
    # A failed write leaves the transition uncertain, so the attempt stays open for
    # a later claim to classify.
    with contextlib.suppress(Exception):
        failure_decision = await store.sandbox.fail_admin_sandbox_deletion(
            **fence,
            error=error,
            retain_pending=retain_pending,
            attempt_correlation_id=correlation_id,
            failure_code=failure_code,
            sandbox_manager_status=sandbox_manager_status,
            retry_class=retry_class,
            cleanup_outcome=attempt.cleanup_outcome,
        )
    if failure_decision is not None and not failure_decision.recorded:
        await attempt.lease_expired(failure_code, sandbox_manager_status, retry_class)
    if not isinstance(cause, Exception):
        return  # Cancellation, raised again by the caller.
    logger.warning(
        "Sandbox archive/delete request did not complete",
        extra={
            "sandbox_id": fence["sandbox_id"],
            "correlation_id": correlation_id,
            "attempt_number": claim.get("deletion_attempt_number"),
            "failure_type": type(cause).__name__,
            "request_phase": attempt.request_phase if attempt.discarding else "archive_delete",
            "stage": failure_stage,
            "failure_code": failure_code,
            "retry_class": retry_class,
            "retry_scheduled": (
                failure_decision.retry_scheduled if failure_decision is not None else None
            ),
            "retry_at": (
                failure_decision.retry_at.isoformat()
                if failure_decision is not None and failure_decision.retry_at is not None
                else None
            ),
            "terminal_reason": (
                failure_decision.terminal_reason if failure_decision is not None else None
            ),
            "failure_transition_recorded": (
                failure_decision.recorded if failure_decision is not None else None
            ),
            "cleanup_outcome": attempt.cleanup_outcome,
            "sandbox_manager_status": sandbox_manager_status,
        },
    )


async def retire_deleted_session_sandboxes(store: Storage) -> int:
    """Stop, then queue deletion of, each sandbox whose every chat was deleted.

    One that never recorded a container has nothing to stop.

    A later pass finds a stopped one and deletes it, archived first where archives
    are enabled. One that did not fit on its host's disk is asked for again later,
    always with an archive. Returns how many requests were accepted.
    """
    accepted = 0
    # Not ``for_deployment``: an unreadable policy must raise and skip this pass,
    # not read as "disabled" and discard without an archive.
    policy = await store.host_pool.sandbox_archive_policy()
    discard = not SandboxArchiveConfiguration.from_policy(policy).bucket
    for row in await store.sandbox.sandboxes_of_deleted_sessions(
        archives_enabled=not discard, limit=DELETED_SESSIONS_BATCH
    ):
        with bind(sandbox_id=row.get("sandbox_id")):
            container_id = row["container_id"]
            if row["state"] == "running" and container_id is not None:
                result = await store.sandbox.request_deleted_sessions_stop(
                    sandbox_id=str(row["sandbox_id"]),
                    generation=int(row["generation"]),
                    container_id=str(container_id),
                    actor_id=DELETED_SESSIONS_ACTOR,
                )
            else:
                result = await store.sandbox.request_admin_delete(
                    sandbox_id=str(row["sandbox_id"]),
                    generation=int(row["generation"]),
                    container_id=container_id,
                    last_activity_at=row["last_activity_at"],
                    actor_id=DELETED_SESSIONS_ACTOR,
                    admin_ip="internal",
                    # Without a container there is nothing to archive.
                    discard=discard or container_id is None,
                    source="system",
                )
            if result == "accepted":
                accepted += 1
    return accepted


async def coordinate_sandbox_deletions(
    store: Storage,
    *,
    interval_seconds: float = POLL_SECONDS,
    deleted_sessions_interval_seconds: float = DELETED_SESSIONS_SWEEP_SECONDS,
) -> None:
    """Retry durable deletion requests and sweep sandboxes whose chats were all deleted.

    To pack and send a sandbox can take hours, so those requests have a loop of their own, and
    every other request goes ahead meanwhile. The sweep waits for neither: requests that keep
    failing can keep the queue from emptying.
    """
    succeeded = pass_recorder()
    #: The deletion loops whose last look at the queue failed, by ``packing``.
    failing: set[bool] = set()

    async def delete_due(*, packing: bool) -> None:
        looked = partial(failing.discard, packing)
        while True:
            try:
                while await delete_one_archived_sandbox(store, packing=packing, claimed=looked):
                    looked()
                looked()
            except Exception:
                failing.add(packing)
                logger.warning("Sandbox deletion coordinator pass failed")
            await asyncio.sleep(interval_seconds)

    async def sweep() -> None:
        while True:
            try:
                await retire_deleted_session_sandboxes(store)
                # Here because this loop's passes are short: one deletion can take hours.
                if not failing:
                    succeeded()
            except Exception:
                logger.warning("Deleted-session sandbox sweep failed")
            await asyncio.sleep(deleted_sessions_interval_seconds)

    async with asyncio.TaskGroup() as loops:
        loops.create_task(sweep())
        loops.create_task(delete_due(packing=False))
        loops.create_task(delete_due(packing=True))

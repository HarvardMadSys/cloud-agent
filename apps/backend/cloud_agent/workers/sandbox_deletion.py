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
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_archive.sandbox_archive import (
    ArchiveParts,
    S3SandboxArchiveStore,
    SandboxArchiveConfiguration,
    SandboxArchiveError,
    SandboxArchiveUnavailable,
    SandboxArchiveVerificationError,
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
from cloud_agent_shared.sandbox_archive_settings import GIB, MAX_DELETION_ARCHIVE_BYTES

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

    from cloud_agent.ports.sandbox import DeletionFailureDecision
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)
#: Outlasts every step but the archive's packing and upload, which renew the claim. A request
#: whose worker was killed is taken up again this long after its last renewal.
CLAIM_TTL_SECONDS = 900
CLAIM_RENEWAL_SECONDS = 120.0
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
#: Who stops and deletes those sandboxes, in their trajectory and audit rows.
DELETED_SESSIONS_ACTOR = "user-deletion-sweeper"


class _DeletionFence(TypedDict):
    sandbox_id: str
    request_id: str
    claim_token: str
    generation: int
    container_id: str


def _validate_receipt(receipt: dict[str, Any], expected: dict[str, Any]) -> None:
    """Refuse a host answer belonging to any other request or container."""
    if any(receipt.get(key) != value for key, value in expected.items()):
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
        "Check that the control plane and host use the same credential.",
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


#: Why a host refused to pack a sandbox, by the status it answers.
_PACKING_REFUSALS = {
    413: "The sandbox is larger than an archive may be "
    f"({MAX_DELETION_ARCHIVE_BYTES // GIB} GiB). It can only be deleted without an archive. ",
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
        if status in {401, 403, 404, 409, 410} or status in _PACKING_REFUSALS:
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


def _prearchive_failure_is_retryable(cause: BaseException) -> bool:
    """Keep transient failures queued when no host archive barrier exists."""
    if isinstance(cause, SandboxManagerError):
        status = cause.status_code
        return status <= 0 or status in {408, 425, 429} or status >= 500
    if isinstance(cause, SandboxArchiveUnavailable):
        return False
    if isinstance(cause, (SandboxArchiveError, asyncio.TimeoutError, httpx.TimeoutException)):
        return True
    return not isinstance(cause, ValueError)


def _verify_stopped_status(status: dict[str, Any], expected: dict[str, Any]) -> None:
    """Require live host proof that this exact container is stopped or dead, and idle."""
    identity = {
        "thread_id": expected["thread_id"],
        "origin_thread_id": expected["thread_id"],
        "sandbox_id": expected["sandbox_id"],
        "generation": expected["generation"],
        "container_id": expected["container_id"],
    }
    if any(status.get(key) != value for key, value in identity.items()):
        raise ValueError("The owning host reported a different sandbox identity.")
    if status.get("running") is not False or status.get("docker_status") not in {"stopped", "dead"}:
        raise ValueError("The owning host did not prove that the sandbox is stopped.")
    terminal_count = status.get("terminal_count")
    operation_count = status.get("operation_count")
    counts_valid = (
        isinstance(terminal_count, int)
        and not isinstance(terminal_count, bool)
        and isinstance(operation_count, int)
        and not isinstance(operation_count, bool)
    )
    if (
        not counts_valid
        or terminal_count != 0
        or operation_count != 0
        or status.get("busy") is not False
        or status.get("group_busy") is not False
        or status.get("snapshotting") is not False
    ):
        raise ValueError("The owning host reports active sandbox work.")


@dataclass
class _Attempt:
    """One claimed deletion request, and how far this attempt at it got."""

    store: Storage
    claim: dict[str, Any]
    fence: _DeletionFence
    correlation_id: str | None
    stage: str = "sandbox_manager_resolution"
    request_phase: str = "resolve_sandbox_manager"
    cleanup_outcome: str = "not_required"
    sandbox_manager: Any = None
    payload: dict[str, Any] | None = None
    host: dict[str, Any] | None = None
    configuration_error: str | None = None
    prepare_started: bool = False
    #: By this attempt or an earlier one.
    archive_verified: bool = False

    @classmethod
    def claimed(cls, store: Storage, claim: dict[str, Any]) -> _Attempt:
        """Start an attempt at the request this worker just claimed."""
        correlation_id = claim.get("deletion_attempt_correlation_id")
        return cls(
            store=store,
            claim=claim,
            fence={
                "sandbox_id": str(claim["id"]),
                "request_id": str(claim["deletion_request_id"]),
                "claim_token": str(claim["deletion_claim_token"]),
                "generation": int(claim["generation"]),
                "container_id": str(claim["container_id"]),
            },
            correlation_id=str(correlation_id) if correlation_id is not None else None,
            archive_verified=claim["deletion_state"] == "archived",
        )

    @property
    def discarding(self) -> bool:
        """Whether the request removes the container without an archive."""
        return bool(self.claim.get("deletion_discard"))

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


async def delete_one_archived_sandbox(store: Storage) -> bool:
    """Process one fenced request, retaining archives across interrupted deletion.

    The archive's receipt commits before the host may remove the container. From
    then on an error keeps admission blocked and retries the same deletion.
    """
    if await store.sandbox.recover_reclaimed_admin_sandbox_discard(
        reclaimed_quiet_seconds=RECLAIMED_QUIET_SECONDS
    ):
        return True
    claim = await store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=CLAIM_TTL_SECONDS)
    if claim is None:
        return False
    attempt = _Attempt.claimed(store, claim)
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
    payload = attempt.payload = {
        "request_id": fence["request_id"],
        "generation": fence["generation"],
        "expected_container_id": fence["container_id"],
        "sandbox_id": fence["sandbox_id"],
    }
    attempt.request_phase = "discard"
    await attempt.reach("discard_container_removal")
    deleted = await sandbox_manager.discard_sandbox_deletion(
        str(claim["origin_thread_id"]), payload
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
    if deleted.get("deleted") is not True:
        raise ValueError("The host did not confirm container deletion.")
    attempt.request_phase = "complete_discard"
    await attempt.reach("database_finalization")
    completed = await store.sandbox.complete_admin_sandbox_discard(
        **fence, attempt_correlation_id=attempt.correlation_id
    )
    if not completed:
        raise ValueError("Container deletion lost its durable request fence.")


async def _archive_and_delete(attempt: _Attempt) -> None:
    """Archive the container to S3, verify and record the archive, then delete it."""
    store, claim, fence = attempt.store, attempt.claim, attempt.fence
    host = attempt.host = await store.host_pool.get_host(host=str(claim["host"]))
    sandbox_manager = attempt.sandbox_manager = (
        sandbox_manager_for_host(host) if host is not None else None
    )
    if sandbox_manager is None:
        raise SandboxManagerError(503, "The owning sandbox manager is unavailable.")
    thread_id = str(claim["origin_thread_id"])
    if claim.get("deletion_cleanup_required"):
        attempt.payload = {
            "request_id": fence["request_id"],
            "generation": fence["generation"],
            "expected_container_id": fence["container_id"],
            "archive_key": str(claim["deletion_cleanup_archive_key"]),
        }
        # A timed-out abort may still run on the host: no export before it is acknowledged.
        attempt.cleanup_outcome = "pending"
        await attempt.reach("cleanup_abort")
        raise ValueError("Sandbox archive cleanup is waiting for the host.")
    archives = await S3SandboxArchiveStore.for_deployment(store.host_pool)
    if not archives.available:
        raise ValueError("Sandbox archives are not enabled.")
    verified = claim["deletion_state"] == "archived"
    archive_location = claim.get("deletion_archive_key") if verified else None
    key = (
        urlparse(str(archive_location)).path.lstrip("/")
        if archive_location
        else archives.key_for(fence["sandbox_id"], fence["request_id"])
    )
    payload = attempt.payload = {
        "request_id": fence["request_id"],
        "generation": fence["generation"],
        "expected_container_id": fence["container_id"],
        "archive_key": key,
    }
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
    deleted = await sandbox_manager.commit_sandbox_deletion(
        thread_id, {**payload, "sha256": sha256, "size_bytes": size_bytes}
    )
    _validate_receipt(deleted, {**expected, "sha256": sha256, "size_bytes": size_bytes})
    if deleted.get("deleted") is not True:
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

    A lost claim cancels it: another worker has the request.
    """
    task = asyncio.create_task(work)
    try:
        while not (await asyncio.wait({task}, timeout=CLAIM_RENEWAL_SECONDS))[0]:
            try:
                owned = await attempt.store.sandbox.renew_admin_sandbox_deletion_claim(
                    **attempt.fence, ttl_seconds=CLAIM_TTL_SECONDS
                )
            except Exception:
                # The claim outlasts several failed renewals.
                logger.warning("Sandbox deletion claim could not be renewed")
                continue
            if not owned:
                raise ValueError("Sandbox deletion lost its claim.")
    finally:
        task.cancel()
        await asyncio.wait({task})
    return task.result()


async def _answered(call: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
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
    payload: dict[str, Any],
    expected: dict[str, Any],
) -> ArchiveParts:
    """Have the host pack the stopped container and upload it; answer what it packed."""
    fence = attempt.fence
    await attempt.reach("stop_verification")
    status = await sandbox_manager.shared_chat_sandbox_status(thread_id, timeout=10)
    _verify_stopped_status(
        status,
        {
            "thread_id": thread_id,
            "sandbox_id": fence["sandbox_id"],
            "generation": fence["generation"],
            "container_id": fence["container_id"],
        },
    )
    attempt.prepare_started = True
    await attempt.reach("archive_prepare")
    prepared = await _answered(lambda: sandbox_manager.prepare_sandbox_deletion(thread_id, payload))
    _validate_receipt(prepared, expected)
    archive = ArchiveParts.from_receipt(prepared)
    await attempt.reach("upload_authorization")
    with contextlib.suppress(SandboxArchiveVerificationError):
        # An earlier attempt stored it, and ended before that was recorded.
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


async def _send_parts(
    sandbox_manager: SandboxManagerClient,
    archives: S3SandboxArchiveStore,
    archive: ArchiveParts,
    *,
    thread_id: str,
    upload_id: str,
    payload: dict[str, Any],
    expected: dict[str, Any],
) -> dict[int, str]:
    """Have the host send every part, some in each call; answer S3's ETag of each.

    A part left out of an answer is signed again: S3 refused it, or its request was about to expire.
    """
    receipt = {"sha256": archive.sha256, "size_bytes": archive.size_bytes}
    etags: dict[int, str] = {}

    async def send(numbers: list[int]) -> dict[str, Any]:
        parts = await archives.sign_parts(payload["archive_key"], upload_id, archive, numbers)
        return await sandbox_manager.upload_sandbox_deletion_archive(
            thread_id, {**payload, **receipt, "upload_id": upload_id, "parts": parts}
        )

    pauses = iter(RETRY_PAUSES_SECONDS)
    while missing := [
        number for number in range(1, len(archive.part_sha256s) + 1) if number not in etags
    ]:
        numbers = missing[:PARTS_PER_CALL]
        answer = await _answered(partial(send, numbers))
        _validate_receipt(answer, {**expected, **receipt})
        accepted = {
            part["number"]: str(part["etag"])
            for part in answer.get("parts") or []
            if part["number"] in numbers
        }
        etags |= accepted
        if accepted:
            pauses = iter(RETRY_PAUSES_SECONDS)
        elif (pause := next(pauses, None)) is not None:
            await asyncio.sleep(pause)
        else:
            raise SandboxArchiveError("S3 accepted none of the archive's parts.")
    return etags


async def _record_failure(attempt: _Attempt, cause: BaseException) -> None:
    """Abort what the host started, decide whether to retry, and record why.

    A control plane that shuts down aborts nothing: the host keeps the archive it packed, and the
    next worker goes on with it.

    Upload URLs are credentials: persist or log no SDK or HTTP error's text.
    """
    store, claim, fence = attempt.store, attempt.claim, attempt.fence
    correlation_id = attempt.correlation_id
    failure_stage = attempt.stage
    failure_code, sandbox_manager_status, retry_class = _deletion_failure_details(
        failure_stage, cause
    )
    await attempt.record(sandbox_manager_status)
    abort_acknowledged = False
    if (
        isinstance(cause, Exception)
        and not attempt.discarding
        and not attempt.archive_verified
        and attempt.sandbox_manager is not None
        and attempt.payload is not None
        and (attempt.prepare_started or claim.get("deletion_cleanup_required"))
    ):
        attempt.cleanup_outcome = "pending"
        await attempt.record(sandbox_manager_status)
        try:
            # An expired claimant must not abort a newer worker's operation.
            owned = await store.sandbox.renew_admin_sandbox_deletion_claim(
                **fence,
                ttl_seconds=300,
                for_cleanup=True,
                cleanup_archive_key=str(attempt.payload["archive_key"]),
            )
            if owned:
                aborted = await attempt.sandbox_manager.abort_sandbox_deletion(
                    str(claim["origin_thread_id"]), attempt.payload
                )
                _validate_receipt(
                    aborted,
                    {
                        "request_id": fence["request_id"],
                        "container_id": fence["container_id"],
                        "archive_key": attempt.payload["archive_key"],
                    },
                )
                abort_acknowledged = aborted.get("aborted") is True
                attempt.cleanup_outcome = "acknowledged" if abort_acknowledged else "unconfirmed"
            else:
                attempt.cleanup_outcome = "unconfirmed"
        except Exception:
            attempt.cleanup_outcome = "unconfirmed"
        await attempt.record(sandbox_manager_status)
    elif (
        not attempt.discarding
        and not attempt.prepare_started
        and not claim.get("deletion_cleanup_required")
    ):
        # Nothing to abort yet: release a permanent precondition for operator review.
        abort_acknowledged = not _prearchive_failure_is_retryable(cause)
    # A discard may already have removed the container: retry that exact request.
    retain_pending = attempt.discarding or attempt.archive_verified or not abort_acknowledged
    if attempt.discarding:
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
                "The container is retained; the request will retry when the host is available."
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

    A later pass finds a stopped one and deletes it, archived first where archives
    are enabled. Returns how many requests were accepted.
    """
    accepted = 0
    # Not ``for_deployment``: an unreadable policy must raise and skip this pass,
    # not read as "disabled" and discard without an archive.
    policy = await store.host_pool.sandbox_archive_policy()
    discard = not SandboxArchiveConfiguration.from_policy(policy).bucket
    for row in await store.sandbox.sandboxes_of_deleted_sessions(limit=DELETED_SESSIONS_BATCH):
        if row["state"] == "running":
            result = await store.sandbox.request_deleted_sessions_stop(
                sandbox_id=str(row["sandbox_id"]),
                generation=int(row["generation"]),
                container_id=str(row["container_id"]),
                actor_id=DELETED_SESSIONS_ACTOR,
            )
        else:
            result = await store.sandbox.request_admin_delete(
                sandbox_id=str(row["sandbox_id"]),
                generation=int(row["generation"]),
                container_id=str(row["container_id"]),
                last_activity_at=row["last_activity_at"],
                actor_id=DELETED_SESSIONS_ACTOR,
                admin_ip="internal",
                discard=discard,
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

    Requests that keep failing can keep the queue from emptying, so the sweep does
    not wait for it to.
    """
    loop = asyncio.get_running_loop()
    next_sweep = loop.time()
    while True:
        if loop.time() >= next_sweep:
            next_sweep = loop.time() + deleted_sessions_interval_seconds
            try:
                await retire_deleted_session_sandboxes(store)
            except Exception:
                logger.warning("Deleted-session sandbox sweep failed")
        try:
            while await delete_one_archived_sandbox(store):
                if loop.time() >= next_sweep:
                    break
        except Exception:
            logger.warning("Sandbox deletion coordinator pass failed")
        await asyncio.sleep(interval_seconds)

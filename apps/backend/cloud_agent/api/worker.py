"""The runner-facing worker surface: claim, report, settle, finish.

Each call carries a per-attempt token whose ``(job_id, attempt_id, lease_generation)``
fence the store checks. A 409 tells the worker to stop: its lease is gone.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from cloud_agent.api._body_limits import (
    HostBodyLimitRoute,
    payload_too_large,
    read_bounded_body,
)
from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS, database_unavailable
from cloud_agent.api._sensitive_routes import no_store, no_store_exception
from cloud_agent.api._workspace_access import _workspace_id, _workspace_not_ready
from cloud_agent.api.deps import (
    bearer_token,
    credentials_unverifiable,
    get_agent_app_credentials,
    get_owner_directory,
    get_source_control,
    get_storage,
    get_work_signal,
    require_store,
)
from cloud_agent.api.errors import as_http_exception, error_response, typed_error
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.api.workspace_errors import _sandbox_manager_http_error
from cloud_agent.application.file_restores import record_ended_restore
from cloud_agent.application.model_connections import ResidencyGone, residency_credential
from cloud_agent.application.pending_messages import settle_queue_when_possible
from cloud_agent.application.residency import close_due_residencies, residency_ttl_s
from cloud_agent.application.ssh_servers import push_ssh_access
from cloud_agent.application.turn_claim import ClaimStorage, hand_over_claim
from cloud_agent.attachments.models import AttachmentLeaseLost, AttachmentView
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.execution import FAILED, QUEUED, RUNNING, TERMINAL_STATES
from cloud_agent.domain.goals import GoalReportEnvelope
from cloud_agent.domain.reservation_refusals import ReservationDeferred
from cloud_agent.goals.controller import continue_after_finish
from cloud_agent.goals.report import parse_goal_report, unavailable
from cloud_agent.logging_utils import get_logger
from cloud_agent.measurement.measurement_ingest import Owner
from cloud_agent.measurement.measurement_persistence import persist_measurement
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    hydrate_shared_sandbox_manager,
    refuses_our_credential,
    sandbox_manager_for_attempt,
)
from cloud_agent.schemas.hosts import HostResidencyEstablishResponse
from cloud_agent.schemas.resources import (  # noqa: TC001
    WorkerResourcesRequest,
    WorkerTurnResourcesRequest,
)
from cloud_agent.schemas.workers import (
    WorkerAckResponse,
    WorkerAttachmentContentResponse,
    WorkerAttachmentListResponse,
    WorkerClaimRequest,
    WorkerClaimResponse,
    WorkerContinuityRequest,
    WorkerEnvironmentSnapshotReport,
    WorkerFinishRequest,
    WorkerHeartbeatRequest,
    WorkerHeartbeatResponse,
    WorkerMeasurementRequest,
    WorkerMeasurementResponse,
    WorkerReleaseRequest,
    WorkerSandboxAbandonRequest,
    WorkerSandboxAdmissionRequest,
    WorkerSandboxForgetRequest,
    WorkerSandboxForgetResponse,
    WorkerSandboxProcessRequest,
    WorkerSandboxReserveRequest,
    WorkerSandboxResidencyRequest,
    WorkerSandboxRunningRequest,
    WorkerSandboxSettleRequest,
    WorkerTerminalSuspendRequest,
    WorkerThreadSandbox,
    WorkerWaitRequest,
    WorkerWaitResponse,
)
from cloud_agent.source_control.git_identity import residency_github_fields
from cloud_agent.source_control.source_control_runtime import (
    SourceControlRuntime,  # noqa: TC001 — FastAPI resolves it.
)
from cloud_agent.tokens import (
    InvalidAgentToken,
    SigningKeyMissing,
    mint_residency_mcp_token,
    parse_worker_token,
)
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping
from cloud_agent.workers.work_signal import WorkSignal  # noqa: TC001 — FastAPI resolves it.
from cloud_agent_shared.shared_protocol import CLAIM_REQUEST_TIMEOUT_S
from cloud_agent_shared.subscriptions import is_subscription_source

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from cloud_agent.domain.execution import ClaimRow, JobRow
    from cloud_agent.ports import (
        ConversationCommands,
        ConversationQueries,
        ExecutionQueries,
        GoalRepository,
        GoalWakeupRepository,
        OperationMeasurements,
        PendingMessageRepository,
        ProjectRepository,
        ResidencyRepository,
        SandboxRepository,
        SkillRepository,
        SourceControlRepository as SourceControlPort,
    )
    from cloud_agent.ports.file_restores import FileRestoreRepository
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient


MAX_TURN_RESOURCES_BODY_BYTES = 16 * 1024

#: How long after its request a claim may still be handed over. The rest of the host's wait is
#: for returning the claim to the queue and telling the host so.
CLAIM_HAND_OVER_DEADLINE_S = CLAIM_REQUEST_TIMEOUT_S - 10

#: How long a turn that was handed back stays in the queue before a host may claim it again.
RELEASE_RETRY_DELAY_S = 30

#: How long past the hand-over's deadline a claim is still given back while the database is out of
#: reach. It ends before the host drops the request, unless taking the turn itself passed that
#: deadline. The claim is given back even then, though the host no longer hears of it.
CLAIM_RETURN_S = 8

#: The pause between two tries of it.
CLAIM_RETURN_PAUSE_S = 0.5


class _BoundedTurnResourcesRoute(HostBodyLimitRoute):
    """The host body ceiling, and a smaller one with a fixed 422 for turn-resource reports."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap the resource-report endpoint specially; the rest generically."""
        if (
            not self.path.endswith("/turn-resources")
            or self.methods is None
            or "POST" not in self.methods
        ):
            return super().get_route_handler()
        handler = APIRoute.get_route_handler(self)

        async def bounded_handler(request: Request) -> Response:
            body = await read_bounded_body(request, MAX_TURN_RESOURCES_BODY_BYTES)
            if body is None:
                return payload_too_large(MAX_TURN_RESOURCES_BODY_BYTES, "A turn resource snapshot")
            # Request.body() reads this cache; the stream is already consumed.
            request._body = body
            try:
                response = await handler(request)
            except RequestValidationError:
                # Fixed, so a malformed report's content stays out of answers and logs.
                return error_response(422, "invalid_request", "Invalid turn resource snapshot.")
            except HTTPException as exc:
                no_store_exception(exc)
                raise
            return no_store(response)

        return bounded_handler


router = APIRouter(prefix="/v1/agent", route_class=_BoundedTurnResourcesRoute)

# The deployment's log pipeline selects on this logger name.
logger = get_logger("cloud_agent.api.routes")


class _WorkerStorage(ClaimStorage, Protocol):
    """Capabilities reached by runner endpoints and their claim/finish helpers."""

    conversation_commands: ConversationCommands
    conversation_queries: ConversationQueries
    execution_queries: ExecutionQueries
    file_restores: FileRestoreRepository
    goal_wakeups: GoalWakeupRepository
    goals: GoalRepository
    operation_measurements: OperationMeasurements
    pending_messages: PendingMessageRepository
    projects: ProjectRepository
    residency: ResidencyRepository
    sandbox: SandboxRepository
    skills: SkillRepository
    source_control: SourceControlPort


def _worker_claims(authorization: str | None, job_id: str) -> dict[str, Any]:
    """The lease fence of the worker token a request for ``job_id`` carries.

    Called by each handler, not declared as a dependency: FastAPI runs dependencies
    before it reports an invalid body, so a runner's 422 would turn into a 401 or 409.
    """
    token = bearer_token(authorization)
    if not token:
        raise typed_error(401, "unauthorized", "Missing worker token.")
    try:
        claims = parse_worker_token(token)
    except InvalidAgentToken as exc:
        raise typed_error(401, "unauthorized", f"Invalid worker token: {exc}") from exc
    except SigningKeyMissing as exc:
        # The token may be good: a runner takes a 401 as final but retries a 503.
        raise credentials_unverifiable("worker") from exc
    if claims["job_id"] != job_id:
        raise _lease_lost()
    return {key: claims[key] for key in ("attempt_id", "lease_generation")}


def _lease_lost() -> HTTPException:
    """The 409 every fenced worker write raises when its lease is gone."""
    return typed_error(
        409, "lease_lost", "This attempt no longer holds the job lease; stop all work immediately."
    )


def _turn_summary_conflict() -> HTTPException:
    """The 409 for a snapshot the store's ordering rules refuse: the lease is fine, a retry is not."""
    return typed_error(
        409,
        "turn_summary_conflict",
        "This turn resource snapshot conflicts with the one already stored "
        "for this attempt; do not retry it.",
    )


async def _restore_terminal_suspension(
    job_store: _WorkerStorage,
    sandbox_manager: SandboxManagerClient | None,
    *,
    workspace_id: str,
    job_id: str,
    lease_generation: int,
) -> None:
    """Best-effort compensation after a worker fails to finalize a resume.

    Not for a turn that ended meanwhile: its terminals may be resumed already, and nothing would
    resume them again.
    """
    if sandbox_manager is None:
        return
    try:
        job = await job_store.conversation_queries.get_job(job_id)
        ended = job is None or job["state"] in TERMINAL_STATES
    except Exception:
        # What failed the finish may fail this read too. The caller reports the first failure, and
        # an ending by anyone else marks the terminals for the replay.
        logger.warning("agent_terminal_compensation_unread", exc_info=True)
        ended = False
    if ended:
        return
    try:
        await sandbox_manager.suspend_terminals(workspace_id, job_id=job_id)
    except SandboxManagerError:
        logger.warning(
            "agent_terminal_resume_compensation_failed",
            exc_info=True,
            extra={
                "event": "agent_terminal_resume_compensation_failed",
                "workspace_id": workspace_id,
                "job_id": job_id,
                "lease_generation": lease_generation,
            },
        )


async def _worker_sandbox_manager(
    job_store: _WorkerStorage, job: JobRow, *, attempt_id: int
) -> SandboxManagerClient | None:
    """The retained owner for worker-side terminal coordination.

    ``None`` only when the attempt never reserved a group. With a group, a missing
    sandbox manager is a routing failure, never a successful no-op.
    """
    if job.get("thread_sandbox") is None:
        return None
    sandbox_manager = await sandbox_manager_for_attempt(job_store.host_pool, attempt_id)
    sandbox_manager = await hydrate_shared_sandbox_manager(job, sandbox_manager)
    if sandbox_manager is None:
        raise SandboxManagerError(
            503, "The retained workspace owner is unavailable.", answered=False
        )
    return sandbox_manager


async def _required_sandbox_manager(
    job_store: _WorkerStorage, job: JobRow, *, attempt_id: int
) -> SandboxManagerClient:
    """The retained owner of a turn that must have reserved a group."""
    try:
        sandbox_manager = await _worker_sandbox_manager(job_store, job, attempt_id=attempt_id)
    except SandboxManagerError as exc:
        raise _sandbox_manager_http_error(exc) from exc
    if sandbox_manager is None:
        raise _workspace_not_ready()
    return sandbox_manager


#: How long a finish waits for the sandbox manager: less than its runner waits for the finish.
_FINISH_RESUME_TIMEOUT_S = 10.0


async def _resume_before_finish(
    job_store: _WorkerStorage, job: JobRow, *, attempt_id: int
) -> tuple[SandboxManagerClient | None, SandboxManagerError | None]:
    """Resume the terminals of a turn that is ending: their manager, and why they are left.

    They are left to the terminal replay when the manager does not confirm it. The agent's work
    is done, and the outcome does not depend on the terminals. The replay asks until the manager
    confirms, and a manager that restarts holds no terminal.
    """
    workspace_id, job_id = _workspace_id(job), str(job["id"])
    sandbox_manager = None
    try:
        async with asyncio.timeout(_FINISH_RESUME_TIMEOUT_S):
            sandbox_manager = await _worker_sandbox_manager(job_store, job, attempt_id=attempt_id)
            if sandbox_manager is not None:
                await sandbox_manager.resume_terminals(workspace_id, job_id=job_id)
    except (SandboxManagerError, TimeoutError) as exc:
        logger.warning(
            "agent_finish_terminals_left",
            exc_info=True,
            extra={"event": "agent_finish_terminals_left", "job_id": job_id},
        )
        if isinstance(exc, SandboxManagerError):
            return sandbox_manager, exc
        return sandbox_manager, SandboxManagerError(
            503, "The live workspace is unavailable.", answered=False
        )
    return sandbox_manager, None


def _failed_for_its_manager(job: JobRow, state: str, failure: SandboxManagerError | None) -> bool:
    """Whether a turn reported as failed never reached its agent while its manager is down.

    The manager is then why it failed, and the turn can still run. A host hands such a turn back
    itself. It reports one here on the last attempt that it allows the turn, and a host of an
    earlier release on every attempt. Refused, the turn is left to its lease, whose end returns it
    to the queue while it has retries.
    """
    sandbox = job.get("thread_sandbox")
    if failure is None or sandbox is None or state != FAILED or job["cancel_requested"]:
        return False
    if str(job["id"]) in (sandbox.get("admitted_job_id"), sandbox.get("last_settled_job_id")):
        return False
    if sandbox.get("active_attempt_id") is not None:
        # Not given back, so the end of the lease would mark the chat's context lost.
        return False
    return not failure.answered or failure.status_code >= 500


async def _return_claim(job_store: _WorkerStorage, claim: ClaimRow, *, deadline: float) -> bool:
    """Give an unused claim back to the queue; whether that was done.

    The outage that failed the hand-over often fails this as well, and the turn would then show as
    running until its lease ends. So it is tried again while the database is out of reach. The
    attempt's fence makes a repeat harmless.
    """
    until = max(deadline, asyncio.get_running_loop().time()) + CLAIM_RETURN_S
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout_at(until):
            while True:
                try:
                    return await job_store.attempt_commands.release_claim(
                        job_id=claim["id"],
                        attempt_id=claim["attempt_id"],
                        lease_generation=claim["lease_generation"],
                        reason="claim_failed",
                        retry_after_seconds=RELEASE_RETRY_DELAY_S,
                    )
                except Exception as exc:
                    if not database_unavailable(exc):
                        return False
                await asyncio.sleep(CLAIM_RETURN_PAUSE_S)
    return False


@router.post("/worker/claim", response_model=WorkerClaimResponse | None)
async def worker_claim(
    body: WorkerClaimRequest,
    claiming_host: dict[str, Any] = Depends(authenticate_host),
    store: _WorkerStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    owners: Any = Depends(get_owner_directory),
    signal: WorkSignal | None = Depends(get_work_signal),
) -> Response | None:
    """Claim the next queued job and mint its attempt's tokens; ``null`` when there is none.

    Enrolled hosts only: the answer carries the job's repository, prompt and tokens.
    """
    deadline = asyncio.get_running_loop().time() + CLAIM_HAND_OVER_DEADLINE_S
    job_store = require_store(store)
    from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
    from cloud_agent.settings import integer_setting

    claim = None
    # A turn needs its host's manager before its agent starts. One that refuses the credential
    # would fail each try, so the turn waits in the queue until the host is updated.
    if not await refuses_our_credential(claiming_host):
        claim = await job_store.attempt_commands.claim_job(
            worker_id=body.worker_id,
            lease_ttl_seconds=body.lease_ttl_seconds,
            host=claiming_host["host"],
            host_credential_hash=claiming_host["credential_hash"],
            claim_attestation=body.attestation.model_dump(),
            expected_deployment_sha=(os.environ.get("AGENT_DEPLOYMENT_SHA") or "").strip() or None,
            max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
            running_turn_exceptions=running_turn_exceptions_may_exist(),
        )
    if signal is not None:
        signal.claim_answered(
            claiming_host["host"], claimed=None if claim is None else str(claim["id"])
        )
    if claim is None:
        return None
    try:
        async with asyncio.timeout_at(deadline):
            answer = await hand_over_claim(
                job_store,
                claim,
                app_credentials=app_credentials,
                owners=owners,
                attestation=body.attestation,
                host=claiming_host["host"],
            )
        # Serialized here, not by FastAPI once this has returned: a stored value that JSON
        # cannot carry must return the claim too.
        return Response(answer.model_dump_json(by_alias=True), media_type="application/json")
    except (Refused, Unavailable) as exc:
        # The claim is already released or ended.
        raise as_http_exception(exc) from exc
    except Exception as exc:
        # Otherwise the job would wait out a lease nothing uses and be charged a retry.
        logger.warning(
            "agent_job_claim_failed",
            exc_info=True,
            extra={"event": "agent_job_claim_failed", "job_id": claim["id"]},
        )
        released = await _return_claim(job_store, claim, deadline=deadline)
        raise typed_error(
            503,
            "claim_failed",
            "This job's claim could not be prepared; it has been returned "
            "to the queue and no attempt was spent."
            if released
            else "This job's claim could not be prepared or returned to the "
            "queue; its lease decides what happens next.",
            **{"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from exc


@router.post("/worker/wait", response_model=WorkerWaitResponse)
async def worker_wait(
    body: WorkerWaitRequest,
    claiming_host: dict[str, Any] = Depends(authenticate_host),
    signal: WorkSignal | None = Depends(get_work_signal),
) -> WorkerWaitResponse:
    """Hold an idle host's request until there may be work, then answer.

    Answers the token for the host's next wait and the newest unclaimed environment
    run, never a job. 404 where nothing listens for work.
    """
    if signal is None:
        raise typed_error(
            404, "not_found", "This listener does not signal work; poll the claim instead."
        )
    try:
        async with STOP_NOTICE.ends_wait():
            token = await signal.wait(body.since, body.timeout_seconds, host=claiming_host["host"])
    except ProcessStopping:
        # A failed wait has the host pause before its next claim; an answer would have it claim
        # at once, from a process that is closing.
        raise typed_error(503, "stopping", "The control plane is stopping.") from None
    return WorkerWaitResponse(token=token, environment=signal.environment_token())


@router.post("/worker/jobs/{job_id}/heartbeat", response_model=WorkerHeartbeatResponse)
async def worker_heartbeat(
    job_id: str,
    body: WorkerHeartbeatRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerHeartbeatResponse:
    """Renew the attempt's lease and learn about pending cancellation."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    beat = await job_store.attempt_commands.heartbeat(
        **claims,
        lease_ttl_seconds=body.lease_ttl_seconds,
    )
    if not beat["ok"]:
        raise _lease_lost()
    return WorkerHeartbeatResponse(
        ok=True, state=beat["state"], cancel_requested=beat["cancel_requested"]
    )


#: How long after its attempt ends a startup measurement is accepted: a short turn can end
#: before the runner's background delivery lands, and a worker token has no expiry.
MEASUREMENT_GRACE_S = 3600.0


def _measurement_window_open(attempt: dict[str, Any], *, now: datetime) -> bool:
    """Whether a measurement may still be filed: while the attempt runs, or briefly after."""
    if attempt.get("status") == "running":
        return True
    finished_at = attempt.get("finished_at")
    return isinstance(finished_at, datetime) and now - finished_at <= timedelta(
        seconds=MEASUREMENT_GRACE_S
    )


@router.post(
    "/worker/jobs/{job_id}/measurements",
    response_model=WorkerMeasurementResponse,
)
async def worker_record_measurement(
    job_id: str,
    body: WorkerMeasurementRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerMeasurementResponse:
    """Store one finished measurement without requiring a still-live lease."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    if (
        str(body.record.get("producer") or "") != "runner"
        or str(body.record.get("operation") or "") != "attempt.startup"
    ):
        raise typed_error(
            422,
            "measurement_rejected",
            "the worker endpoint accepts only runner-rooted attempt.startup records",
        )
    attempt = await job_store.execution_queries.get_attempt(
        job_id=job_id, attempt_id=claims["attempt_id"]
    )
    if attempt is None or int(attempt["lease_generation"]) != claims["lease_generation"]:
        raise _lease_lost()
    now = datetime.now(UTC)
    if not _measurement_window_open(attempt, now=now):
        raise _lease_lost()
    job = await job_store.conversation_queries.get_job(job_id)
    if job is None:
        raise typed_error(404, "not_found", "No such job.")
    attempt_sandbox = attempt.get("thread_sandbox")
    attempt_sandbox = attempt_sandbox if isinstance(attempt_sandbox, dict) else {}
    current_sandbox = job.get("thread_sandbox")
    current_sandbox = current_sandbox if isinstance(current_sandbox, dict) else {}
    owner = Owner(
        owner_id=str(job.get("user_id") or "") or None,
        job_id=job_id,
        thread_id=str(attempt.get("thread_id") or job.get("thread_id") or "") or None,
        sandbox_id=str(attempt_sandbox.get("sandbox_id") or current_sandbox.get("sandbox_id") or "")
        or None,
        host_id=str(attempt.get("host_id") or "") or None,
        **claims,
    )
    if body.run is None:
        # Payload-declared producer names are not trusted.
        raise typed_error(
            422,
            "measurement_rejected",
            "a producer must state its experiment manifest with its record",
        )
    result, reason = await persist_measurement(
        capability=job_store.operation_measurements,
        record=body.record,
        owner=owner,
        run=body.run,
        now=now,
    )
    if result in {"conflict", "run_conflict"}:
        return WorkerMeasurementResponse(
            result=result,
            measurement_id=str(body.record.get("measurement_id") or ""),
            reason=(
                "this measurement id already names different contents"
                if result == "conflict"
                else "this run id already names a different experiment"
            ),
        )
    if result == "rejected":
        raise typed_error(422, "measurement_rejected", reason)
    return WorkerMeasurementResponse(
        result=result, measurement_id=str(body.record.get("measurement_id") or "")
    )


@router.get("/worker/jobs/{job_id}/attachments", response_model=WorkerAttachmentListResponse)
async def worker_list_attachments(
    job_id: str,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAttachmentListResponse:
    """List the conversation's uploads, so a fresh container can restore all of them."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    try:
        rows = await job_store.attachments.list_worker_attachments(
            job_id=job_id,
            **claims,
        )
    except AttachmentLeaseLost as exc:
        raise _lease_lost() from exc
    return WorkerAttachmentListResponse(
        attachments=[AttachmentView.model_validate(row) for row in rows]
    )


@router.get(
    "/worker/jobs/{job_id}/attachments/{attachment_id}",
    response_model=WorkerAttachmentContentResponse,
)
async def worker_read_attachment(
    job_id: str,
    attachment_id: int,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAttachmentContentResponse:
    """Read one upload's bytes, from the token's own conversation only."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    try:
        found = await job_store.attachments.read_worker_attachment(
            job_id=job_id,
            **claims,
            attachment_id=attachment_id,
        )
    except AttachmentLeaseLost as exc:
        raise _lease_lost() from exc
    if found is None:
        raise typed_error(404, "upload_not_found", "Upload not found.")
    path, content, content_type = found
    return WorkerAttachmentContentResponse(
        id=attachment_id,
        path=path,
        content_type=content_type,
        content_base64=base64.b64encode(content).decode("ascii"),
    )


@router.post("/worker/jobs/{job_id}/continuity", response_model=WorkerAckResponse)
async def worker_report_continuity(
    job_id: str,
    body: WorkerContinuityRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Record which continuity rung this attempt runs on."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    recorded = await job_store.attempt_commands.record_continuity_mode(
        **claims,
        mode=body.mode,
        context_status=body.context_status,
    )
    if not recorded:
        raise _lease_lost()
    return WorkerAckResponse(ok=True)


async def _worker_thread_id(job_store: ConversationQueries, job_id: str) -> str:
    """Resolve the claimed job's thread for restartable-sandbox writes."""
    thread_id = await job_store.job_thread_id(job_id)
    if not thread_id:
        raise HTTPException(status_code=409, detail="this job has no chat thread")
    return thread_id


@router.post(
    "/worker/jobs/{job_id}/sandbox/reserve",
    response_model=WorkerThreadSandbox,
)
async def worker_reserve_thread_sandbox(
    job_id: str,
    body: WorkerSandboxReserveRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerThreadSandbox:
    """Reserve immutable one-chat/one-container identity before Docker create."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    thread_id = await _worker_thread_id(job_store.conversation_queries, job_id)
    try:
        row = await job_store.sandbox.reserve_thread_sandbox(
            thread_id=thread_id,
            **claims,
            host=body.host,
            sandbox_id=body.sandbox_id,
            container_name=body.container_name,
            runtime_id=body.runtime_id,
            runtime_version=body.runtime_version,
            sandbox_image_digest=body.sandbox_image_digest,
            execution_profile=body.execution_profile.value,
            resident_slot_capacity=body.resident_slot_capacity,
            memory_limit=body.memory_limit,
            cpu_limit=body.cpu_limit,
            disk_limit_mib=body.disk_limit_mib,
            stop_timeout_seconds=body.stop_timeout_seconds,
            fork_helper_version=body.fork_helper_version,
        )
    except ReservationDeferred as exc:
        # The host takes any 409 for a lost lease and stops without a word, so the turn would
        # otherwise wait out a lease nothing uses and be charged an attempt.
        if not await job_store.attempt_commands.release_claim(
            job_id=job_id, **claims, reason=exc.type
        ):
            raise _lease_lost() from exc
        logger.info(
            "agent_turn_released",
            extra={
                "event": "agent_turn_released",
                "job_id": job_id,
                "attempt_id": claims["attempt_id"],
                "reason": exc.type,
            },
        )
        raise as_http_exception(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if row is None:
        raise _lease_lost()
    asked = await job_store.file_restores.asked_so_far(sandbox_id=row["sandbox_id"])
    return WorkerThreadSandbox.model_validate(
        {**row, "restores_asked_until": asked.until, "restores_unanswered": asked.unanswered}
    )


@router.post("/worker/jobs/{job_id}/environment-snapshot", status_code=204)
async def worker_report_environment_snapshot(
    job_id: str,
    body: WorkerEnvironmentSnapshotReport,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> Response:
    """Record what a new workspace did with its installation snapshot."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    try:
        recorded = await job_store.environment_snapshots.record_use(
            job_id=job_id,
            **claims,
            snapshot_id=body.snapshot_id,
            outcome=body.outcome,
            base_sha=body.base_sha,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not recorded:
        raise _lease_lost()
    return Response(status_code=204)


@router.post(
    "/worker/jobs/{job_id}/sandbox/running",
    response_model=WorkerThreadSandbox,
)
async def worker_mark_thread_sandbox_running(
    job_id: str,
    body: WorkerSandboxRunningRequest,
    background: BackgroundTasks,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerThreadSandbox:
    """Confirm the exact retained container reached RUNNING."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    thread_id = await _worker_thread_id(job_store.conversation_queries, job_id)
    row = await job_store.sandbox.mark_thread_sandbox_running(
        thread_id=thread_id,
        **claims,
        sandbox_generation=body.sandbox_generation,
        activation_generation=body.activation_generation,
        container_id=body.container_id,
        context_status=body.context_status,
    )
    if row is None:
        raise _lease_lost()
    # Read after the group became running, so it holds every SSH change the claim
    # missed; the sandbox manager keeps the newer whichever arrives first.
    background.add_task(push_ssh_access, job_store, thread_ids=[thread_id])
    return WorkerThreadSandbox.model_validate(row)


@router.post(
    "/worker/jobs/{job_id}/sandbox/residency",
    response_model=HostResidencyEstablishResponse,
)
async def worker_establish_shared_sandbox_residency(
    job_id: str,
    body: WorkerSandboxResidencyRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> HostResidencyEstablishResponse:
    """Bind a member residency to its connection's key before the supervisor opens a CLI."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    thread_id = await _worker_thread_id(job_store.conversation_queries, job_id)
    host = await job_store.host_pool.host_for_job(job_id=job_id)
    if host is None or not host.get("host"):
        raise _lease_lost()
    row = await job_store.residency.establish_residency(
        thread_id=thread_id,
        **claims,
        host=str(host["host"]),
        sandbox_id=body.sandbox_id,
        ttl_seconds=residency_ttl_s(),
    )
    if row is None:
        raise _lease_lost()
    try:
        credential, revision, plan = await residency_credential(
            job_store,
            job=row,
            row=row,
            host=str(host["host"]),
            fence={"job_id": job_id, **claims},
        )
    except ResidencyGone as exc:
        raise _lease_lost() from exc
    if not credential and not is_subscription_source(row.get("model_connection_id")):
        # A resident process outlives an attempt-scoped token. Only an owner's own
        # subscription has no credential to hand over.
        await job_store.residency.release_residency(
            thread_id=thread_id,
            generation=int(row["generation"]),
            host=str(host["host"]),
        )
        raise HTTPException(
            status_code=503,
            detail="a renewable shared-session credential could not be minted",
        )
    recorded = await job_store.sandbox.record_shared_thread_residency(
        thread_id=thread_id,
        **claims,
        sandbox_id=body.sandbox_id,
        residency_generation=int(row["generation"]),
    )
    if not recorded:
        await job_store.residency.release_residency(
            thread_id=thread_id,
            generation=int(row["generation"]),
            host=str(host["host"]),
        )
        raise _lease_lost()
    return HostResidencyEstablishResponse(
        thread_id=thread_id,
        generation=int(row["generation"]),
        credential=credential,
        model=row.get("model"),
        model_connection_revision=revision,
        model_connection_plan=plan,
        # Later turns are other jobs, so the MCP credential follows the residency.
        mcp_credential=mint_residency_mcp_token(
            thread_id=thread_id, residency_generation=int(row["generation"])
        ),
        **await residency_github_fields(job_store.source_control, thread_id, row),
    )


@router.post(
    "/worker/jobs/{job_id}/sandbox/process",
    response_model=WorkerAckResponse,
)
async def worker_record_thread_sandbox_process(
    job_id: str,
    body: WorkerSandboxProcessRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Fence and record a replacement Agent CLI process generation."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    thread_id = await _worker_thread_id(job_store.conversation_queries, job_id)
    recorded = await job_store.sandbox.record_thread_sandbox_process(
        thread_id=thread_id,
        **claims,
        sandbox_generation=body.sandbox_generation,
        activation_generation=body.activation_generation,
        residency_generation=body.residency_generation,
        process_generation=body.process_generation,
    )
    if not recorded:
        raise _lease_lost()
    return WorkerAckResponse(ok=True)


@router.post(
    "/worker/jobs/{job_id}/sandbox/admit",
    response_model=WorkerAckResponse,
)
async def worker_admit_thread_sandbox_turn(
    job_id: str,
    body: WorkerSandboxAdmissionRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Persist at-most-once admission before the prompt reaches the CLI."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    thread_id = await _worker_thread_id(job_store.conversation_queries, job_id)
    recorded = await job_store.sandbox.admit_thread_sandbox_turn(
        thread_id=thread_id,
        job_id=job_id,
        **claims,
        sandbox_generation=body.sandbox_generation,
        activation_generation=body.activation_generation,
        residency_generation=body.residency_generation,
        files_point=body.files_point,
        files_point_reason=body.files_point_reason,
    )
    if not recorded:
        raise _lease_lost()
    for restore in body.files_restores:
        await record_ended_restore(
            job_store.file_restores,
            restore.id,
            restore.model_dump(exclude={"id"}, exclude_none=True),
            thread_id=thread_id,
        )
    if body.files_restores_heard is not None:
        await job_store.file_restores.close_unanswered(
            thread_id=thread_id, **body.files_restores_heard.model_dump()
        )
    return WorkerAckResponse(ok=True)


async def _record_repository_bases(
    job_store: _WorkerStorage,
    job_id: str,
    claims: dict[str, Any],
    bases: dict[str, str] | None,
) -> None:
    """Fence the starting commits against the same attempt at settle and finish."""
    if not bases:
        return
    recorded = await job_store.projects.record_thread_repository_bases(
        job_id=job_id, **claims, repository_bases=list(bases.items())
    )
    if not recorded:
        raise _lease_lost()


@router.post(
    "/worker/jobs/{job_id}/sandbox/settle",
    response_model=WorkerThreadSandbox,
)
async def worker_settle_thread_sandbox(
    job_id: str,
    body: WorkerSandboxSettleRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerThreadSandbox:
    """Persist the native context boundary before arming idle deactivation."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    thread_id = await _worker_thread_id(job_store.conversation_queries, job_id)
    await _record_repository_bases(job_store, job_id, claims, body.repository_bases)
    row = await job_store.sandbox.settle_thread_sandbox(
        thread_id=thread_id,
        **claims,
        sandbox_generation=body.sandbox_generation,
        activation_generation=body.activation_generation,
        residency_generation=body.residency_generation,
        job_id=job_id,
        context_status=body.context_status,
        native_session_id=body.native_session_id,
        base_sha=body.base_sha,
        idle_timeout_seconds=body.idle_timeout_seconds,
        prompt_lost=body.prompt_lost,
    )
    if row is None:
        raise _lease_lost()
    return WorkerThreadSandbox.model_validate(row)


@router.post(
    "/worker/jobs/{job_id}/sandbox/abandon",
    response_model=WorkerThreadSandbox,
)
async def worker_abandon_thread_sandbox(
    job_id: str,
    body: WorkerSandboxAbandonRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerThreadSandbox:
    """Release a failed activation; ambiguous admission becomes LOST unless it can go on."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    thread_id = await _worker_thread_id(job_store.conversation_queries, job_id)
    row = await job_store.sandbox.abandon_thread_sandbox(
        thread_id=thread_id,
        **claims,
        sandbox_generation=body.sandbox_generation,
        activation_generation=body.activation_generation,
        lost=body.lost,
        interrupted=body.interrupted,
        native_session_id=body.native_session_id,
        detail=body.detail,
        idle_timeout_seconds=body.idle_timeout_seconds,
        checkpoint_valid=body.checkpoint_valid,
    )
    if row is None:
        raise _lease_lost()
    if int(row.get("residency_generation") or 0) > 0:
        # The supervisor closes the member's process on abandon, and its residency
        # ends too; the generation fence spares a concurrent successor.
        await job_store.residency.release_residency(
            thread_id=thread_id,
            generation=int(row["residency_generation"]),
            host=str(row["host"]),
        )
    return WorkerThreadSandbox.model_validate(row)


@router.post("/worker/jobs/{job_id}/sandbox/forget", response_model=WorkerSandboxForgetResponse)
async def worker_forget_unused_sandbox(
    job_id: str,
    body: WorkerSandboxForgetRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerSandboxForgetResponse:
    """Forget a new chat's sandbox that was never made, so that another host may take the chat."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    forgotten = await job_store.sandbox.forget_unused_sandbox(
        thread_id=await _worker_thread_id(job_store.conversation_queries, job_id),
        **claims,
        sandbox_id=body.sandbox_id,
        sandbox_generation=body.sandbox_generation,
        activation_generation=body.activation_generation,
    )
    if forgotten is None:
        raise _lease_lost()
    return WorkerSandboxForgetResponse(forgotten=forgotten)


@router.post("/worker/jobs/{job_id}/resources", response_model=WorkerAckResponse)
async def worker_report_resources(
    job_id: str,
    body: WorkerResourcesRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Record one closed attempt's resource and timing telemetry; idempotent."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    recorded = await job_store.attempt_commands.record_attempt_resources(
        **claims,
        rollup=body.model_dump(),
    )
    if not recorded:
        raise _lease_lost()
    return WorkerAckResponse(ok=True)


@router.post("/worker/jobs/{job_id}/turn-resources", response_model=WorkerAckResponse)
async def worker_report_turn_resources(
    job_id: str,
    body: WorkerTurnResourcesRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Record one cumulative snapshot of the turn's resources, ordered by ``report_seq``.

    Resending an acknowledged snapshot succeeds.
    """
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    result = await job_store.attempt_commands.record_attempt_turn_summary(
        **claims,
        measurement_id=body.measurement_id,
        report_seq=body.report_seq,
        state=body.state,
        summary=body.model_dump(),
    )
    if result == "lease_lost":
        raise _lease_lost()
    if result == "conflict":
        raise _turn_summary_conflict()
    return WorkerAckResponse(ok=True)


@router.post("/worker/jobs/{job_id}/terminals/suspend", response_model=WorkerAckResponse)
async def worker_suspend_terminals(
    job_id: str,
    body: WorkerTerminalSuspendRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Fence terminal writes, then freeze retained PTYs for a protected phase."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    job = await job_store.conversation_queries.get_job(job_id)
    if job is None:
        raise _lease_lost()
    workspace_id = _workspace_id(job)
    event_id = await job_store.attempt_commands.append_event(
        **claims,
        event_type="lifecycle",
        payload={"phase": body.phase},
    )
    if event_id is None:
        raise _lease_lost()
    sandbox_manager = await _required_sandbox_manager(
        job_store, job, attempt_id=claims["attempt_id"]
    )
    try:
        await sandbox_manager.suspend_terminals(workspace_id, job_id=job_id)
    except SandboxManagerError as exc:
        raise typed_error(503, "workspace_unavailable", exc.message) from exc
    return WorkerAckResponse(ok=True)


@router.post("/worker/jobs/{job_id}/terminals/resume", response_model=WorkerAckResponse)
async def worker_resume_terminals(
    job_id: str,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Resume retained PTYs, then atomically publish workspace readiness."""
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    job = await job_store.conversation_queries.get_job(job_id)
    if job is None:
        raise _lease_lost()
    workspace_id = _workspace_id(job)
    fenced = await job_store.sandbox.fence_terminal_workspace(
        **claims,
    )
    if not fenced:
        raise _lease_lost()
    sandbox_manager = await _required_sandbox_manager(
        job_store, job, attempt_id=claims["attempt_id"]
    )
    restore = partial(
        _restore_terminal_suspension,
        job_store,
        sandbox_manager,
        workspace_id=workspace_id,
        job_id=job_id,
        lease_generation=claims["lease_generation"],
    )
    try:
        await sandbox_manager.resume_terminals(workspace_id, job_id=job_id)
    except SandboxManagerError as exc:
        await restore()
        raise typed_error(503, "workspace_unavailable", exc.message) from exc
    try:
        event_id = await job_store.attempt_commands.append_event(
            **claims,
            event_type="lifecycle",
            payload={"phase": "workspace_ready"},
        )
    except Exception:
        await restore()
        raise
    if event_id is None:
        await restore()
        raise _lease_lost()
    return WorkerAckResponse(ok=True)


@router.post("/worker/jobs/{job_id}/release", response_model=WorkerAckResponse)
async def worker_release(
    job_id: str,
    body: WorkerReleaseRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
) -> WorkerAckResponse:
    """Hand a claimed turn back to the queue, without spending an attempt.

    Refused once the turn was admitted to the CLI: replaying its prompt would run it twice.
    """
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    released = await job_store.attempt_commands.release_claim(
        job_id=job_id,
        **claims,
        reason=body.reason,
        retry_after_seconds=body.retry_after_seconds or RELEASE_RETRY_DELAY_S,
    )
    if not released:
        raise typed_error(
            409,
            "turn_not_releasable",
            "This turn cannot be returned to the queue: it has started, its "
            "lease has moved on, or it is no longer running. Nothing was "
            "changed; its lease decides what happens next.",
        )
    logger.info(
        "agent_turn_released",
        extra={
            "event": "agent_turn_released",
            "job_id": job_id,
            "attempt_id": claims["attempt_id"],
            "reason": body.reason,
        },
    )
    return WorkerAckResponse(ok=True, state=QUEUED)


async def _goal_envelope_for_turn(
    job: JobRow, queries: ConversationQueries
) -> GoalReportEnvelope | None:
    """How this turn's final message read, if it was an automatic goal round.

    A truncated message is ``unavailable``, not an absent report: the report sits at
    its end, and an absent one would keep the goal working forever.
    """
    if job.get("goal_id") is None or job.get("turn_source") != "goal":
        return None
    message = await queries.latest_assistant_message_state(job_id=str(job["id"]))
    if message is not None and message["truncated"]:
        return GoalReportEnvelope.from_parsed(
            unavailable("the runtime truncated this turn's final message")
        )
    text = None if message is None else str(message["content"])
    return GoalReportEnvelope.from_parsed(parse_goal_report(text))


@router.post("/worker/jobs/{job_id}/finish", response_model=WorkerAckResponse)
async def worker_finish(
    job_id: str,
    body: WorkerFinishRequest,
    authorization: str | None = Header(None),
    store: _WorkerStorage | None = Depends(get_storage),
    source_control: SourceControlRuntime | None = Depends(get_source_control),
    owners: Any = Depends(get_owner_directory),
) -> WorkerAckResponse:
    """End this attempt, then send the owner's waiting messages and the goal's next round.

    A finish is acknowledged even while the GitHub App cannot be loaded.
    """
    job_store = require_store(store)
    claims = _worker_claims(authorization, job_id)
    job = await job_store.conversation_queries.get_job(job_id)
    if job is None:
        raise _lease_lost()
    workspace_id = _workspace_id(job)
    if body.state not in TERMINAL_STATES:
        raise typed_error(400, "invalid_request", f"state must be one of {list(TERMINAL_STATES)}")
    fenced = await job_store.sandbox.fence_terminal_workspace(
        **claims,
    )
    if not fenced:
        raise _lease_lost()
    sandbox_manager, terminals_left = await _resume_before_finish(
        job_store, job, attempt_id=claims["attempt_id"]
    )
    if terminals_left is not None and _failed_for_its_manager(job, body.state, terminals_left):
        raise typed_error(503, "workspace_unavailable", terminals_left.message)
    restore = partial(
        _restore_terminal_suspension,
        job_store,
        sandbox_manager,
        workspace_id=workspace_id,
        job_id=job_id,
        lease_generation=claims["lease_generation"],
    )
    # Read before the outcome commits, so both land in one transaction.
    goal_envelope = await _goal_envelope_for_turn(job, job_store.conversation_queries)
    try:
        await _record_repository_bases(job_store, job_id, claims, body.repository_bases)
        ok = await job_store.attempt_commands.transition(
            job_id=job_id,
            **claims,
            from_states=(RUNNING,),
            to_state=body.state,
            detail=body.detail,
            base_sha=body.base_sha,
            goal_envelope=goal_envelope,
            terminals_left=terminals_left is not None,
        )
    except Exception:
        await restore()
        raise
    if not ok:
        await restore()
        raise _lease_lost()
    # Before the goal, and guarded: the turn is decided, and a runner's retry
    # would find no transition left to make.
    github_app = None if source_control is None else source_control.github
    if job.get("thread_id") is not None:
        try:
            await settle_queue_when_possible(
                job_store,
                thread_id=str(job["thread_id"]),
                owners=owners,
                github_app=github_app,
            )
        except Exception:
            logger.warning(
                "agent_pending_queue_settle_failed",
                extra={
                    "event": "agent_pending_queue_settle_failed",
                    "job_id": job_id,
                    "thread_id": job.get("thread_id"),
                },
                exc_info=True,
            )
    if job["cancel_requested"]:
        try:
            await close_due_residencies(job_store, str(job["thread_id"]))
        except Exception:
            # The maintenance pass closes it.
            logger.warning(
                "agent_stopped_turn_process_close_failed",
                extra={"event": "agent_stopped_turn_process_close_failed", "job_id": job_id},
                exc_info=True,
            )
    # Before the acknowledgement: the page stops polling when it sees no next
    # round. The wakeup is durable, so on a failure the reaper consumes it.
    try:
        await continue_after_finish(
            store=job_store,
            job_id=job_id,
            thread_id=job.get("thread_id"),
            github_app=github_app,
            owners=owners,
        )
    except Exception:
        logger.warning(
            "agent_goal_continuation_failed",
            extra={"event": "agent_goal_continuation_failed", "job_id": job_id},
            exc_info=True,
        )
    return WorkerAckResponse(ok=True, state=body.state)

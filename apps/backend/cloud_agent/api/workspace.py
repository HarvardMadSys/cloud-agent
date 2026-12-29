"""The retained workspace: files, terminals and git state, through the sandbox manager.

Retained mutations are fenced through the durable thread-wide barrier
(`_require_mutable_workspace_ready`). An attached terminal's input, resize and kill go through
`_terminal_control`: one read, and no start fence, since none can start the container.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import re
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Protocol
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from cloud_agent.api._admitted_bodies import AdmittedBodyRoute
from cloud_agent.api._local_auth import terminal_open_fence
from cloud_agent.api._operation_measurements import (
    FILE_READ_STAGE,
    measured_body,
    measured_call,
    measured_response,
    profiling_answer_headers,
    record_measurement,
)
from cloud_agent.api._owner_auth import (
    OWNER_STREAM_MAX_S,
    _no_such_job,
    _owned_job,
    owner_stream_closes_at,
    owner_stream_guard,
    require_agent_owner,
)
from cloud_agent.api._stream_slots import DOWNLOAD_SLOTS
from cloud_agent.api._terminal_access import (
    ATTACH_WAIT_S,
    TerminalAccess,
    require_terminal_repositories,
    terminal_access,
)
from cloud_agent.api._workspace_access import (
    _TERMINAL_ID_PATTERN,
    _fenced_sandbox_manager,
    _registered_sandbox_manager,
    _require_workspace_sandbox,
    _require_workspace_started,
    _sandbox_manager_for_job,
    _terminal_control_manager,
    _workspace_id,
    _workspace_not_ready,
)
from cloud_agent.api._workspace_repositories import (
    WorkspaceRepositories,
    open_repositories,
    require_every_repository,
)
from cloud_agent.api.deps import get_agent_app_credentials, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.threads import _SSE_HEADERS
from cloud_agent.api.workspace_errors import (
    _sandbox_manager_http_error,
    _workspace_not_materialized,
)
from cloud_agent.application.kept_logins import keep_terminal_sign_in, keeps_sign_in
from cloud_agent.application.subscriptions import subscription_offer
from cloud_agent.application.terminal_coordination import resume_settled_terminal
from cloud_agent.environments.environments import EnvironmentAccessRevoked, EnvironmentNotFound
from cloud_agent.logging_utils import get_logger
from cloud_agent.measurement import measurement_writer
from cloud_agent.measurement.operation_measurement import (
    FILE_CANDIDATES,
    FILES_LIST,
    TERMINAL_CREATE,
    TERMINAL_LIST,
    TERMINAL_OPEN,
    TERMINAL_STREAM,
    continuation,
    file_operation,
    operation as measured_operation,
    root_scope,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas.workspace import (
    MAX_WORKSPACE_WRITE_CHARACTERS,
    MAX_WORKSPACE_WRITE_REQUEST_BYTES,
    AgentGitWorkspaceMetadataResponse,
    AgentGitWorkspaceResponse,
    AgentKeptSignInResponse,
    AgentTerminalSessionCreateRequest,
    AgentTerminalSessionInputRequest,
    AgentTerminalSessionListResponse,
    AgentTerminalSessionResizeRequest,
    AgentTerminalSessionResponse,
    AgentWorkspaceImagesResponse,
    AgentWorkspaceResponse,
    AgentWorkspaceWriteRequest,
)
from cloud_agent.source_control.entitlement import RepoAccessUnavailable
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping
from cloud_agent_shared import log_context
from cloud_agent_shared.subscriptions import subscription_runtime
from cloud_agent_shared.workspace_browser import WorkspacePathError, normalize_workspace_path

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.measurement.operation_measurement import Selection
    from cloud_agent.ports import (
        ConversationQueries,
        OperationMeasurements,
        SandboxRepository,
        SourceControlRepository as SourceControlPort,
    )
    from cloud_agent.ports.environments import EnvironmentBindingRepository
    from cloud_agent.ports.subscription_logins import SubscriptionLoginRepository
    from cloud_agent.sandbox_manager.sandbox_manager_client import (
        SandboxManagerClient,
        SandboxManagerStream,
    )


router = APIRouter(prefix="/v1/agent")

logger = get_logger("cloud_agent.api.routes")


_SAVE_UNCONFIRMED = (
    "The server did not confirm the save. Open the file again to see whether it was saved."
)


class _WriteFileRoute(AdmittedBodyRoute):
    """Saving a file carries the whole of it."""

    admit = staticmethod(require_agent_owner)
    body_limit: ClassVar[int] = MAX_WORKSPACE_WRITE_REQUEST_BYTES
    body_name: ClassVar[str] = "A file save"
    places: ClassVar[str] = "file saves"
    text_limit: ClassVar[int | None] = MAX_WORKSPACE_WRITE_CHARACTERS


class _WorkspaceStorage(Protocol):
    """The six capabilities the workspace surface reaches for."""

    conversation_queries: ConversationQueries
    operation_measurements: OperationMeasurements
    sandbox: SandboxRepository
    source_control: SourceControlPort
    subscription_logins: SubscriptionLoginRepository

    @property
    def environments(self) -> EnvironmentBindingRepository:
        """Environment persistence needed by this flow."""
        ...


def _terminal_sandbox_manager_http_error(exc: SandboxManagerError) -> HTTPException:
    """Preserve terminal errors while presenting a missing workspace as a conflict."""
    if _workspace_not_materialized(exc):
        return typed_error(
            409, "workspace_unavailable", "This chat has no live terminal workspace."
        )
    return _sandbox_manager_http_error(exc)


async def _require_mutable_workspace_ready(*, job: JobRow, store: SandboxRepository) -> None:
    """Fence retained mutations through the durable thread-wide barrier."""
    _require_workspace_sandbox(job)
    thread_id = job.get("thread_id")
    if not thread_id or not await store.thread_workspace_ready(thread_id=str(thread_id)):
        raise _workspace_not_ready()


def _team_environment_revoked(refusal: EnvironmentAccessRevoked) -> HTTPException:
    """The 409 opening a terminal answers, for an operation on one already open."""
    return HTTPException(status_code=409, detail=str(refusal))


async def _terminal_owner_workspace(
    *,
    job_id: str,
    user: dict[str, Any],
    store: _WorkspaceStorage | None,
    app_credentials: Any | None,
    require_ready: bool = False,
    recheck_entitlement: bool = True,
    recheck_team_access: bool = True,
    access: TerminalAccess | None = None,
    reconnects: bool = False,
) -> tuple[JobRow, Any]:
    """Authorize one terminal operation and return its private sandbox manager.

    Creating or attaching rechecks repository entitlement, which ``access`` records. Once attached,
    the stream and the input recheck it about once a minute (:class:`TerminalAccess`), so that input
    does not enumerate GitHub installations per keystroke. A page that ``reconnects`` to a terminal
    goes on as its input does while GitHub does not answer. Delete skips it so a revoked owner can always clean up. On a
    team's environment the shell holds the team's values, so every operation but the kill also
    rechecks the membership that bound them (``recheck_team_access``).

    Counts no start: only opening a terminal can start the container, and it takes its fence
    (:func:`_fenced_sandbox_manager`) right before it asks.
    """
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    if recheck_team_access and job.get("environment_binding_id"):
        try:
            await job_store.environments.require_binding_access(
                str(user["user_id"]), str(job["environment_binding_id"])
            )
        except EnvironmentAccessRevoked as exc:
            raise _team_environment_revoked(exc) from exc
    _require_workspace_started(job)
    if require_ready:
        ready = job.get(
            "thread_sandbox"
        ) is not None and await job_store.sandbox.thread_workspace_ready(
            thread_id=str(job["thread_id"])
        )
        if not ready:
            raise _workspace_not_ready()
    if recheck_entitlement:
        owner = (str(user["user_id"]), _workspace_id(job))
        again = reconnects and access is not None and access.knows(*owner)
        check = partial(
            require_terminal_repositories if again else require_every_repository,
            job=job,
            user=user,
            store=job_store,
            app_credentials=app_credentials,
        )
        if access is not None and again:
            await access.recheck(*owner, check, wait_s=ATTACH_WAIT_S)
        else:
            await check()
            if access is not None:
                access.confirm(*owner)
    sandbox_manager = await _registered_sandbox_manager(job_store, job)
    if sandbox_manager is None:
        raise typed_error(
            409, "workspace_unavailable", "This deployment has no live sandbox manager."
        )
    if job.get("terminal_resume_pending"):
        # This job's own host's manager, which holds the retained workspace.
        if not await resume_settled_terminal(
            _workspace_id(job),
            job_id=job_id,
            sandbox_manager=sandbox_manager,
        ):
            raise typed_error(
                503, "workspace_unavailable", "The settled terminal workspace is still resuming."
            )
        await job_store.sandbox.mark_terminal_resume_complete(job_id=job_id)
        job["terminal_resume_pending"] = False
    return job, sandbox_manager


def _member_sign_in(job: JobRow) -> dict[str, Any]:
    """The member a sign-in terminal runs its agent CLI's login for, or the refusal.

    Only a chat whose turns run on its agent's own subscription, once the agent has a place in
    its sandbox. ``keep`` says the deployment keeps the sign-in.
    """
    runtime = str(job.get("runtime") or "")
    if (
        subscription_runtime(job.get("model_connection_id")) != runtime
        or subscription_offer(runtime) is None
    ):
        raise typed_error(
            409,
            "subscription_unavailable",
            "This chat does not run on a subscription this deployment offers.",
        )
    sandbox = job.get("thread_sandbox") or {}
    slot = sandbox.get("resident_slot_id")
    if slot is None:
        raise typed_error(
            409,
            "workspace_unavailable",
            "This chat's agent has no place in its sandbox yet. Send a message first.",
        )
    return {
        "runtime_id": runtime,
        "runtime_version": sandbox.get("runtime_version") or None,
        "slot_id": int(slot),
        "thread_id": str(job["thread_id"]),
        "keep": keeps_sign_in(runtime),
    }


async def _terminal_control(
    *,
    job_id: str,
    user: dict[str, Any],
    store: _WorkspaceStorage | None,
    app_credentials: Any | None,
    require_ready: bool,
    call: Callable[[SandboxManagerClient, str], Awaitable[dict[str, Any]]],
    recheck_team_access: bool = True,
    access: TerminalAccess | None = None,
) -> dict[str, Any]:
    """Send an attached terminal its input, a resize or its kill, which passes no ``access``.

    The browser sends about one per keystroke, so one owner-scoped read and a direct call to the
    manager; ownership and readiness refuse as in :func:`_terminal_owner_workspace`, which takes
    every other case. A manager that restarted does not know a forked chat's alias: it refuses
    before touching the terminal, so the general path registers it and sends the call once more.
    """
    job_store = require_store(store)
    route = await job_store.sandbox.terminal_control_route(job_id=job_id, user_id=user["user_id"])
    if route is None:
        raise _no_such_job(job_id)
    log_context.add(job_id=job_id, thread_id=route.thread_id)
    if recheck_team_access and route.team_access_revoked:
        raise _team_environment_revoked(
            EnvironmentAccessRevoked(
                "This chat uses an environment of a team you are no longer a member of"
            )
        )
    if require_ready and not route.workspace_ready:
        raise _workspace_not_ready()
    if access is not None and route.thread_id is not None:

        async def check() -> None:
            await require_terminal_repositories(
                job=await _owned_job(job_store.conversation_queries, job_id, user),
                user=user,
                store=job_store,
                app_credentials=app_credentials,
            )

        await access.recheck(str(user["user_id"]), route.thread_id, check)
    sandbox_manager = _terminal_control_manager(route)
    if sandbox_manager is not None and route.thread_id is not None:
        try:
            return await call(sandbox_manager, route.thread_id)
        except SandboxManagerError as exc:
            if not _workspace_not_materialized(exc):
                raise _terminal_sandbox_manager_http_error(exc) from exc
    job, sandbox_manager = await _terminal_owner_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        require_ready=require_ready,
        recheck_entitlement=False,
        recheck_team_access=recheck_team_access,
    )
    try:
        return await call(sandbox_manager, _workspace_id(job))
    except SandboxManagerError as exc:
        raise _terminal_sandbox_manager_http_error(exc) from exc


def _confirm_file_answer(measure: Selection, frame: str | None, body: dict[str, Any]) -> bool:
    """Record a file answer's facts, or discard a measurement it does not belong to."""
    kind = str(body.get("kind") or "")
    kind_operation = file_operation(body)
    sandbox_manager_operation = str(body.get("profiling_operation") or "").strip()
    result_operation = (
        ""
        if sandbox_manager_operation and sandbox_manager_operation != kind_operation
        else kind_operation
    )
    if not measure.confirm(result_operation):
        measure.discard()
        return False
    measure.record_answer(FILE_READ_STAGE, frame, body)
    measure.measurement.facts["kind"] = kind
    if kind == "directory":
        measure.measurement.facts["entry_count"] = len(body.get("entries") or [])
    else:
        measure.measurement.facts["content_truncated"] = bool(body.get("truncated"))
        measure.measurement.facts["binary"] = bool(body.get("binary"))
    measure.outcome = "completed"
    return True


def _settle_failed_file_read(
    job_store: _WorkspaceStorage,
    job: JobRow,
    measure: Selection | None,
    *,
    safe_path: str,
) -> None:
    """Report a file read that ended without an answer."""
    if measure is not None and safe_path and measure.request_kind == "files.read":
        # The failed read never said whether it was a list or an open; a guess would corrupt
        # that operation's failure rate.
        measure.discard()
        local_writer = measurement_writer.writer()
        local_writer.counts.rejected += 1
        local_writer.counts.note("ambiguous_file_kind")
    else:
        record_measurement(
            store=job_store,
            job=job,
            measure=measure,
            failure="failed",
        )


@router.get("/jobs/{job_id}/files", response_model=AgentWorkspaceResponse)
async def get_agent_job_workspace_file(
    job_id: str,
    request: Request,
    path: str = Query("", max_length=4096),
    editing: bool = Query(
        False, description="Open a file up to the size a save accepts, not a preview's."
    ),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> Response:
    """Browse the chat's retained workspace through its owning host sandbox manager."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    try:
        safe_path = normalize_workspace_path(path)
    except WorkspacePathError as exc:
        raise typed_error(400, "invalid_path", str(exc)) from exc

    repositories = await open_repositories(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    )
    repositories.require_open(safe_path)

    _require_workspace_sandbox(job)
    scope = root_scope(job, *(FILE_CANDIDATES if safe_path else (FILES_LIST,)))
    sandbox_manager = await _sandbox_manager_for_job(job_store, job)
    if sandbox_manager is None:
        raise typed_error(409, "workspace_unavailable", "This chat has no owning sandbox manager.")
    recorded = False
    with measured_operation(scope, continuing=continuation(request.headers)) as measure:
        try:
            if measure is not None:
                measure.mark(FILE_READ_STAGE)
                if len(scope.candidates) > 1:
                    # A non-root path may be a directory or a file until the answer arrives.
                    measure.name_request("files.read")
            options: dict[str, Any] = {
                **repositories.closed_folders,
                **({"editing": True} if editing else {}),
            }
            frame = measure.begin_call(FILE_READ_STAGE) if measure is not None else None
            try:
                body = await measured_call(
                    measure,
                    FILE_READ_STAGE,
                    call=lambda profiling: sandbox_manager.files(
                        _workspace_id(job),
                        safe_path,
                        profiling=profiling,
                        **options,
                    ),
                    record=False,
                    call_id=frame,
                )
            except SandboxManagerError as exc:
                raise _workspace_read_error(exc, repositories) from exc
            body = repositories.mark_closed(body)
            if measure is not None and not _confirm_file_answer(measure, frame, body):
                recorded = True
                return measured_response(AgentWorkspaceResponse, None, body)
            response = measured_response(AgentWorkspaceResponse, measure, body)
            record_measurement(
                store=job_store,
                job=job,
                measure=measure,
            )
            recorded = True
            return response
        finally:
            if not recorded:
                _settle_failed_file_read(job_store, job, measure, safe_path=safe_path)


_UNSAFE_FILENAME = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')


def _archive_filename(job: JobRow) -> tuple[str, str]:
    """The download's name: an ASCII fallback, and the conversation title in UTF-8."""
    fallback = f"workspace-{job.get('thread_id') or job['id']}.tar.gz"
    title = _UNSAFE_FILENAME.sub("-", str(job.get("title") or "")).strip(" .-")[:80]
    return fallback, f"{title}.tar.gz" if title else fallback


@router.get("/jobs/{job_id}/workspace/archive")
async def download_agent_job_workspace(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> StreamingResponse:
    """Download the chat's whole workspace as one gzipped tar.

    The host builds the archive before answering, so one over its limit is a 413 instead of
    truncated. 429 when the account already has two downloads open.
    """
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    await require_every_repository(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    )
    _require_workspace_started(job)
    if job.get("thread_sandbox") is None:
        raise typed_error(409, "workspace_unavailable", "This chat has no retained workspace.")
    sandbox_manager = await _sandbox_manager_for_job(job_store, job)
    if sandbox_manager is None:
        raise typed_error(409, "workspace_unavailable", "This chat has no owning sandbox manager.")
    # Held until the archive is sent: until then it is a file on the disk the host's chats share.
    slot = DOWNLOAD_SLOTS.acquire(str(user["user_id"]))
    try:
        stream = await sandbox_manager.workspace_archive(_workspace_id(job))
    except SandboxManagerError as exc:
        slot.release()
        raise _sandbox_manager_http_error(exc) from exc
    fallback, filename = _archive_filename(job)
    headers = {
        "Content-Disposition": _attachment(filename, fallback),
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if stream.content_length is not None:
        headers["Content-Length"] = str(stream.content_length)
    return StreamingResponse(slot.hold(stream), media_type="application/gzip", headers=headers)


_IMAGE_MEDIA_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})


def _decoded(encoded: str, noun: str) -> bytes:
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise typed_error(
            502, f"invalid_{noun}", f"The workspace returned an unreadable {noun}."
        ) from exc


def _image_response(body: dict[str, Any]) -> Response:
    """An image read's bytes as themselves, or why there are none."""
    if body.get("omitted_reason") == "too_large":
        raise typed_error(413, "image_too_large", "This image is larger than the image limit.")
    media_type = body.get("media_type")
    encoded = body.get("content_base64")
    if media_type not in _IMAGE_MEDIA_TYPES or not isinstance(encoded, str):
        raise typed_error(415, "not_an_image", "This file is not a PNG, JPEG, GIF or WebP image.")
    return Response(
        _decoded(encoded, "image"),
        media_type=str(media_type),
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            # An image is shown, never run: nothing it names may load.
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


async def _workspace_sandbox_manager(
    job_store: Any, job: JobRow, user: dict[str, Any], app_credentials: Any
) -> tuple[SandboxManagerClient, WorkspaceRepositories]:
    """The owning sandbox manager of a chat the caller may read the workspace of, and its repositories."""
    repositories = await open_repositories(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    )
    return await _owning_sandbox_manager(job_store, job), repositories


async def _whole_workspace_sandbox_manager(
    job_store: Any, job: JobRow, user: dict[str, Any], app_credentials: Any
) -> SandboxManagerClient:
    """The owning sandbox manager, for what reaches every file of the workspace at once."""
    await require_every_repository(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    )
    return await _owning_sandbox_manager(job_store, job)


async def _owning_sandbox_manager(job_store: Any, job: JobRow) -> SandboxManagerClient:
    _require_workspace_sandbox(job)
    sandbox_manager = await _sandbox_manager_for_job(job_store, job)
    if sandbox_manager is None:
        raise typed_error(409, "workspace_unavailable", "This chat has no owning sandbox manager.")
    return sandbox_manager


def _workspace_read_error(
    exc: SandboxManagerError, repositories: WorkspaceRepositories | None = None
) -> HTTPException:
    if repositories is not None:
        repositories.require_led_open(exc)
    if _workspace_not_materialized(exc):
        return typed_error(409, "workspace_unavailable", "This chat has no retained workspace.")
    return _sandbox_manager_http_error(exc)


@router.get("/jobs/{job_id}/files/image")
async def get_agent_job_workspace_image(
    job_id: str,
    path: str = Query(..., min_length=1, max_length=4096),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> Response:
    """One PNG, JPEG, GIF or WebP file from the chat's workspace, as its own bytes."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    try:
        safe_path = normalize_workspace_path(path)
    except WorkspacePathError as exc:
        raise typed_error(400, "invalid_path", str(exc)) from exc
    sandbox_manager, repositories = await _workspace_sandbox_manager(
        job_store, job, user, app_credentials
    )
    repositories.require_open(safe_path)
    try:
        body = await sandbox_manager.file_image(
            _workspace_id(job), safe_path, **repositories.closed_folders
        )
    except SandboxManagerError as exc:
        raise _workspace_read_error(exc, repositories) from exc
    return _image_response(body)


def _attachment(filename: str, fallback: str) -> str:
    """A download's Content-Disposition, with its name in ASCII and in UTF-8."""
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def _file_response(body: dict[str, Any], safe_path: str) -> Response:
    """A file read's bytes as an attachment, or why there are none."""
    if body.get("omitted_reason") == "too_large":
        raise typed_error(413, "file_too_large", "This file is larger than the download limit.")
    encoded = body.get("content_base64")
    if not isinstance(encoded, str):
        raise typed_error(415, "not_a_file", "Only a regular file can be downloaded.")
    name = _UNSAFE_FILENAME.sub("-", safe_path.rsplit("/", 1)[-1])
    return Response(
        _decoded(encoded, "file"),
        # Never the file's own type: a page or a drawing must not open in the app's origin.
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": _attachment(name, "file"),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/jobs/{job_id}/files/download")
async def download_agent_job_workspace_file(
    job_id: str,
    path: str = Query(..., min_length=1, max_length=4096),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> Response:
    """One file from the chat's workspace, up to 10 MiB, as an attachment of its own bytes."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    try:
        safe_path = normalize_workspace_path(path)
    except WorkspacePathError as exc:
        raise typed_error(400, "invalid_path", str(exc)) from exc
    sandbox_manager, repositories = await _workspace_sandbox_manager(
        job_store, job, user, app_credentials
    )
    repositories.require_open(safe_path)
    try:
        body = await sandbox_manager.file_bytes(
            _workspace_id(job), safe_path, **repositories.closed_folders
        )
    except SandboxManagerError as exc:
        raise _workspace_read_error(exc, repositories) from exc
    return _file_response(body, safe_path)


@router.get("/jobs/{job_id}/artifacts/images", response_model=AgentWorkspaceImagesResponse)
async def list_agent_job_artifact_images(
    job_id: str,
    since: float = Query(0.0, ge=0.0),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> AgentWorkspaceImagesResponse:
    """The images saved under the artifacts directory since ``since`` (Unix time), newest first."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    sandbox_manager, repositories = await _workspace_sandbox_manager(
        job_store, job, user, app_credentials
    )
    try:
        body = await sandbox_manager.artifact_images(
            _workspace_id(job), since, **repositories.closed_folders
        )
    except SandboxManagerError as exc:
        raise _workspace_read_error(exc, repositories) from exc
    return AgentWorkspaceImagesResponse.model_validate(body)


async def write_agent_job_workspace_file(
    job_id: str,
    body: AgentWorkspaceWriteRequest,
    path: str = Query(..., min_length=1, max_length=4096),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> AgentWorkspaceResponse:
    """Save one text file directly into the retained chat workspace."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    try:
        safe_path = normalize_workspace_path(path)
    except WorkspacePathError as exc:
        raise typed_error(400, "invalid_path", str(exc)) from exc
    if not safe_path:
        raise HTTPException(status_code=400, detail="A file path is required.")
    repositories = await open_repositories(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    )
    repositories.require_open(safe_path)
    await _require_mutable_workspace_ready(job=job, store=job_store.sandbox)
    sandbox_manager = await _sandbox_manager_for_job(job_store, job)
    if sandbox_manager is None:
        raise typed_error(
            409, "workspace_unavailable", "This deployment has no live sandbox manager."
        )
    try:
        return AgentWorkspaceResponse(
            **(
                await sandbox_manager.write_file(
                    _workspace_id(job), safe_path, body.content, **repositories.closed_folders
                )
            )
        )
    except SandboxManagerError as exc:
        repositories.require_led_open(exc)
        if _workspace_not_materialized(exc):
            raise typed_error(
                409, "workspace_unavailable", "This retained workspace is not materialized."
            ) from exc
        if not exc.answered:
            raise typed_error(503, "workspace_unavailable", _SAVE_UNCONFIRMED) from exc
        raise _sandbox_manager_http_error(exc) from exc


router.add_api_route(
    "/jobs/{job_id}/files",
    write_agent_job_workspace_file,
    methods=["PUT"],
    response_model=AgentWorkspaceResponse,
    route_class_override=_WriteFileRoute,
)


async def _create_terminal(
    *,
    request: Request,
    job: JobRow,
    sandbox_manager: Any,
    body: AgentTerminalSessionCreateRequest,
    user: dict[str, Any],
    store: _WorkspaceStorage | None,
) -> tuple[dict[str, Any], str | None]:
    """Create one PTY in a workspace the caller authorized with ``require_ready``.

    Returns the body ``POST .../terminals`` answers and, when measured, its interaction.
    """
    sign_in = _member_sign_in(job) if body.sign_in else None
    binding_id = job.get("environment_binding_id")
    environment = (
        await require_store(store).environments.get_environment_binding(user["user_id"], binding_id)
        if binding_id and sign_in is None
        else None
    )
    if environment is not None and not environment.required:
        environment = None
    sandbox_manager = _fenced_sandbox_manager(require_store(store), job, sandbox_manager)
    scope = root_scope(job, TERMINAL_OPEN)
    with measured_operation(scope, continuing=continuation(request.headers)) as measure:
        try:
            if measure is not None:
                measure.name_request(TERMINAL_CREATE)
                measure.mark(TERMINAL_CREATE)
            async with terminal_open_fence(
                require_store(store), str(user["user_id"]), sandbox_manager, _workspace_id(job)
            ) as opened:
                try:
                    payload = await measured_call(
                        measure,
                        TERMINAL_CREATE,
                        call=lambda profiling: sandbox_manager.create_terminal(
                            _workspace_id(job),
                            rows=body.rows,
                            cols=body.cols,
                            profiling=profiling,
                            **({"environment": environment} if environment else {}),
                            **({"sign_in": sign_in} if sign_in else {}),
                        ),
                    )
                except SandboxManagerError as exc:
                    raise _terminal_sandbox_manager_http_error(exc) from exc
                opened["terminal"] = payload
            if measure is not None:
                measure.outcome = "completed"
            answer = measured_body(AgentTerminalSessionResponse, measure, payload)
            record_measurement(
                store=require_store(store),
                job=job,
                measure=measure,
            )
            return answer, (measure.interaction_id if measure is not None else None)
        except BaseException:
            record_measurement(
                store=require_store(store),
                job=job,
                measure=measure,
                failure="failed",
            )
            raise


@router.post(
    "/jobs/{job_id}/terminals",
    response_model=AgentTerminalSessionResponse,
)
async def create_agent_job_terminal(
    job_id: str,
    request: Request,
    body: AgentTerminalSessionCreateRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    access: TerminalAccess = Depends(terminal_access),
) -> Response:
    """Open an interactive PTY in the agent's workspace, or its CLI's own login (``sign_in``)."""
    job, sandbox_manager = await _terminal_owner_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        require_ready=True,
        access=access,
    )
    answer, _interaction = await _create_terminal(
        request=request,
        job=job,
        sandbox_manager=sandbox_manager,
        body=body,
        user=user,
        store=store,
    )
    return JSONResponse(answer)


@router.post("/jobs/{job_id}/kept-sign-in", response_model=AgentKeptSignInResponse)
async def keep_agent_job_sign_in(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> AgentKeptSignInResponse:
    """Keep the sign-in the owner just made in this chat's Terminal for their other chats."""
    job, sandbox_manager = await _terminal_owner_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        require_ready=True,
    )
    member = _member_sign_in(job)
    if not member["keep"]:
        return AgentKeptSignInResponse(kept=False)
    try:
        kept = await keep_terminal_sign_in(
            require_store(store),
            sandbox_manager,
            user_id=str(user["user_id"]),
            job_id=job_id,
            thread_id=member["thread_id"],
            runtime=member["runtime_id"],
            slot_id=member["slot_id"],
        )
    except SandboxManagerError as exc:
        raise _terminal_sandbox_manager_http_error(exc) from exc
    return AgentKeptSignInResponse(kept=kept)


@router.get(
    "/jobs/{job_id}/terminals",
    response_model=AgentTerminalSessionListResponse,
)
async def list_agent_job_terminals(
    job_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    access: TerminalAccess = Depends(terminal_access),
) -> Response:
    """List interactive terminals, including exited sessions kept for replay."""
    job, sandbox_manager = await _terminal_owner_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        require_ready=True,
        access=access,
    )
    scope = root_scope(job, TERMINAL_OPEN)
    with measured_operation(scope, continuing=continuation(request.headers)) as measure:
        try:
            if measure is not None:
                measure.name_request(TERMINAL_LIST)
                measure.mark(TERMINAL_LIST)
            try:
                payload = await measured_call(
                    measure,
                    TERMINAL_LIST,
                    call=lambda profiling: sandbox_manager.list_terminals(
                        _workspace_id(job), profiling=profiling
                    ),
                )
            except SandboxManagerError as exc:
                raise _terminal_sandbox_manager_http_error(exc) from exc
            if measure is not None:
                measure.outcome = "completed"
                measure.measurement.facts["terminal_count"] = len(payload.get("terminals") or [])
            response = measured_response(AgentTerminalSessionListResponse, measure, payload)
            record_measurement(
                store=require_store(store),
                job=job,
                measure=measure,
            )
            return response
        except BaseException:
            record_measurement(
                store=require_store(store),
                job=job,
                measure=measure,
                failure="failed",
            )
            raise


#: How the sandbox manager ends each terminal SSE frame, keepalives included.
_SSE_FRAME_END = b"\n\n"


def _terminal_stream_guard(
    request: Request,
    user: dict[str, Any],
    job: JobRow,
    store: _WorkspaceStorage | None,
    app_credentials: Any | None,
) -> Callable[[], Awaitable[bool]]:
    """An owner stream's check that also ends once what the shell reaches is lost.

    That is a repository of the chat, or the team whose values the shell holds.
    """
    user_id = str(user["user_id"])
    binding_id = job.get("environment_binding_id")

    async def repositories() -> None:
        await require_terminal_repositories(
            job=job, user=user, store=store, app_credentials=app_credentials
        )

    async def still_held() -> bool:
        try:
            if binding_id:
                await require_store(store).environments.require_binding_access(
                    user_id, str(binding_id)
                )
            await terminal_access(request).recheck(user_id, _workspace_id(job), repositories)
        except (
            EnvironmentAccessRevoked,
            EnvironmentNotFound,
            HTTPException,
            RepoAccessUnavailable,
        ):
            return False
        return True

    return owner_stream_guard(request, user_id, still_held)


async def _relay_terminal_stream(
    upstream: SandboxManagerStream,
    request: Request,
    still_admitted: Callable[[], Awaitable[bool]] | None = None,
    *,
    first: bytes = b"",
) -> AsyncIterator[bytes]:
    """Relay the sandbox manager's PTY stream until the client leaves or the cap passes.

    It ends too when this process is told to stop. Both end it only between two frames: the
    client resumes after the last sequence it applied. The manager writes a keepalive every 15
    seconds, so a boundary is never far off.

    ``first`` is one whole frame sent ahead of the PTY's own.
    """
    clock = asyncio.get_running_loop().time
    closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
    tail = b""
    try:
        if first:
            yield first
        chunks = aiter(upstream)
        while True:
            between_frames = tail in {b"", _SSE_FRAME_END}
            async with STOP_NOTICE.ends_wait() if between_frames else contextlib.nullcontext():
                chunk = await anext(chunks, None)
            if chunk is None or await request.is_disconnected():
                break
            yield chunk
            # Chunks are cut where the network cut them, not at frames.
            tail = (tail + chunk)[-len(_SSE_FRAME_END) :]
            if tail == _SSE_FRAME_END and clock() >= closes_at:
                break
            if tail == _SSE_FRAME_END and still_admitted is not None and not await still_admitted():
                break
    except ProcessStopping:
        return
    finally:
        await upstream.aclose()


async def _attach_terminal_stream(
    *,
    request: Request,
    job: JobRow,
    sandbox_manager: Any,
    terminal_id: str,
    after: int,
    store: _WorkspaceStorage | None,
    continuing: str | None,
) -> tuple[SandboxManagerStream, dict[str, str]]:
    """Open an authorized terminal's stream at its sandbox manager.

    Returns the stream and its answer's headers. ``continuing`` is the interaction the attach
    belongs to.
    """
    scope = root_scope(job, TERMINAL_OPEN)
    with measured_operation(scope, continuing=continuing) as measure:
        try:
            if measure is not None:
                measure.name_request(TERMINAL_STREAM)
                measure.mark(TERMINAL_STREAM)
            stream_call = measure.begin_call(TERMINAL_STREAM) if measure is not None else None
            try:
                upstream = await measured_call(
                    measure,
                    TERMINAL_STREAM,
                    call=lambda profiling: sandbox_manager.stream_terminal(
                        _workspace_id(job), terminal_id, after=after, profiling=profiling
                    ),
                    record=False,
                    call_id=stream_call,
                )
            except SandboxManagerError as exc:
                raise _terminal_sandbox_manager_http_error(exc) from exc
            if measure is not None:
                measure.record_answer(TERMINAL_STREAM, stream_call, upstream.profiling_answer)
                measure.outcome = "completed"
            headers = (
                _SSE_HEADERS
                if measure is None
                else {**_SSE_HEADERS, **profiling_answer_headers(measure)}
            )
            # The attach handshake alone is measured, so record it now: an hour-long SSE would
            # deliver it too late.
            record_measurement(
                store=require_store(store),
                job=job,
                measure=measure,
            )
            return upstream, headers
        except BaseException:
            record_measurement(
                store=require_store(store),
                job=job,
                measure=measure,
                failure="failed",
            )
            raise


@router.get("/jobs/{job_id}/terminals/{terminal_id}/stream")
async def stream_agent_job_terminal(
    job_id: str,
    request: Request,
    terminal_id: str = Path(..., pattern=_TERMINAL_ID_PATTERN),
    after: int = Query(0, ge=0, le=2**63 - 1),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    access: TerminalAccess = Depends(terminal_access),
) -> StreamingResponse:
    """Relay a resumable private PTY stream without exposing its sandbox manager token.

    Ends after about ``OWNER_STREAM_MAX_S``, between two frames; the client reconnects with
    ``after`` set to the last sequence it applied.
    """
    job, sandbox_manager = await _terminal_owner_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        access=access,
        reconnects=True,
    )
    upstream, headers = await _attach_terminal_stream(
        request=request,
        job=job,
        sandbox_manager=sandbox_manager,
        terminal_id=terminal_id,
        after=after,
        store=store,
        continuing=continuation(request.headers),
    )
    return StreamingResponse(
        _relay_terminal_stream(
            upstream, request, _terminal_stream_guard(request, user, job, store, app_credentials)
        ),
        media_type="text/event-stream",
        headers=headers,
    )


def _session_frame(session: dict[str, Any]) -> bytes:
    """The ``session`` event an opened terminal's stream starts with.

    Encoded as ``JSONResponse`` does, which keeps it on one line.
    """
    data = json.dumps(session, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return f"event: session\ndata: {data}\n\n".encode()


#: Names the terminal an open made when only its attach failed.
_TERMINAL_ID_HEADER = "X-Agent-Terminal-Id"


def _naming_terminal(exc: HTTPException, terminal_id: str) -> HTTPException:
    """``exc``, naming the terminal that stays listed when only its attach failed."""
    return HTTPException(
        status_code=exc.status_code,
        detail=exc.detail,
        headers={**(exc.headers or {}), _TERMINAL_ID_HEADER: terminal_id},
    )


@router.post("/jobs/{job_id}/terminals/open")
async def open_agent_job_terminal(
    job_id: str,
    request: Request,
    body: AgentTerminalSessionCreateRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    access: TerminalAccess = Depends(terminal_access),
) -> StreamingResponse:
    """Open an interactive PTY and its output stream in one round trip.

    The first SSE event, ``session``, carries the body ``POST .../terminals`` answers; the PTY's
    stream from its start follows. Both the create and the attach finish before anything is
    sent, so a refusal is an ordinary error response; one after the create names the terminal in
    ``X-Agent-Terminal-Id``.
    """
    job, sandbox_manager = await _terminal_owner_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        require_ready=True,
        access=access,
    )
    session, interaction = await _create_terminal(
        request=request,
        job=job,
        sandbox_manager=sandbox_manager,
        body=body,
        user=user,
        store=store,
    )
    terminal_id = str(session["id"])
    try:
        upstream, headers = await _attach_terminal_stream(
            request=request,
            job=job,
            sandbox_manager=sandbox_manager,
            terminal_id=terminal_id,
            after=0,
            store=store,
            continuing=interaction or continuation(request.headers),
        )
    except HTTPException as exc:
        raise _naming_terminal(exc, terminal_id) from exc
    return StreamingResponse(
        _relay_terminal_stream(
            upstream,
            request,
            _terminal_stream_guard(request, user, job, store, app_credentials),
            first=_session_frame(session),
        ),
        media_type="text/event-stream",
        headers=headers,
    )


@router.post(
    "/jobs/{job_id}/terminals/{terminal_id}/input",
    response_model=AgentTerminalSessionResponse,
)
async def write_agent_job_terminal_input(
    job_id: str,
    body: AgentTerminalSessionInputRequest,
    terminal_id: str = Path(..., pattern=_TERMINAL_ID_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    access: TerminalAccess = Depends(terminal_access),
) -> AgentTerminalSessionResponse:
    """Write bounded base64 input to an active interactive terminal."""
    return AgentTerminalSessionResponse(
        **await _terminal_control(
            job_id=job_id,
            user=user,
            store=store,
            app_credentials=app_credentials,
            access=access,
            require_ready=True,
            call=lambda sandbox_manager, workspace_id: sandbox_manager.terminal_input(
                workspace_id, terminal_id, data=body.data
            ),
        )
    )


@router.post(
    "/jobs/{job_id}/terminals/{terminal_id}/resize",
    response_model=AgentTerminalSessionResponse,
)
async def resize_agent_job_terminal(
    job_id: str,
    body: AgentTerminalSessionResizeRequest,
    terminal_id: str = Path(..., pattern=_TERMINAL_ID_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    access: TerminalAccess = Depends(terminal_access),
) -> AgentTerminalSessionResponse:
    """Resize an active interactive terminal."""
    return AgentTerminalSessionResponse(
        **await _terminal_control(
            job_id=job_id,
            user=user,
            store=store,
            app_credentials=app_credentials,
            access=access,
            require_ready=True,
            call=lambda sandbox_manager, workspace_id: sandbox_manager.resize_terminal(
                workspace_id, terminal_id, rows=body.rows, cols=body.cols
            ),
        )
    )


@router.delete(
    "/jobs/{job_id}/terminals/{terminal_id}",
    response_model=AgentTerminalSessionResponse,
)
async def delete_agent_job_terminal(
    job_id: str,
    terminal_id: str = Path(..., pattern=_TERMINAL_ID_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> AgentTerminalSessionResponse:
    """Idempotently kill an interactive terminal, whoever may no longer open one."""
    return AgentTerminalSessionResponse(
        **await _terminal_control(
            job_id=job_id,
            user=user,
            store=store,
            app_credentials=app_credentials,
            require_ready=False,
            call=lambda sandbox_manager, workspace_id: sandbox_manager.delete_terminal(
                workspace_id, terminal_id
            ),
            recheck_team_access=False,
        )
    )


async def _agent_job_git_workspace(
    *,
    job_id: str,
    user: dict[str, Any],
    store: _WorkspaceStorage | None,
    app_credentials: Any | None,
    read: Callable[
        [SandboxManagerClient, str, str | None, list[dict[str, Any]] | None],
        Awaitable[dict[str, Any]],
    ],
) -> dict[str, Any]:
    """What ``read`` answers for the job's live workspace, or that there is none."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    repositories = await open_repositories(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    )
    sandbox_manager = await _sandbox_manager_for_job(job_store, job)
    if sandbox_manager is None:
        return {"available": False}
    try:
        return await read(
            sandbox_manager, _workspace_id(job), job.get("base_sha"), repositories.git_mounts
        )
    except SandboxManagerError as exc:
        if _workspace_not_materialized(exc):
            return {"available": False}
        raise _sandbox_manager_http_error(exc) from exc


@router.get("/jobs/{job_id}/git/metadata", response_model=AgentGitWorkspaceMetadataResponse)
async def get_agent_job_git_workspace_metadata(
    job_id: str,
    changes_limit: int | None = Query(
        None,
        ge=0,
        le=10_000,
        description="List the changes only when there are at most this many. Without it, every "
        "change is listed.",
    ),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> AgentGitWorkspaceMetadataResponse:
    """Read a cheap live-workspace revision and changed-path summary."""
    result = await _agent_job_git_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        read=lambda manager, workspace_id, base_sha, mounts: manager.git_metadata(
            workspace_id,
            base_sha=base_sha,
            changes_limit=changes_limit,
            **({"mounts": mounts} if mounts else {}),
        ),
    )
    return AgentGitWorkspaceMetadataResponse.model_validate(result)


@router.get("/jobs/{job_id}/git", response_model=AgentGitWorkspaceResponse)
async def get_agent_job_git_workspace(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> AgentGitWorkspaceResponse:
    """Read live retained-workspace status, diff and recent commits."""
    result = await _agent_job_git_workspace(
        job_id=job_id,
        user=user,
        store=store,
        app_credentials=app_credentials,
        read=lambda manager, workspace_id, base_sha, mounts: manager.git(
            workspace_id,
            base_sha=base_sha,
            **({"mounts": mounts} if mounts else {}),
        ),
    )
    return AgentGitWorkspaceResponse.model_validate(result)


@router.get("/jobs/{job_id}/git/file")
async def download_agent_job_base_file(
    job_id: str,
    path: str = Query(..., min_length=1, max_length=4096),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _WorkspaceStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> Response:
    """One file as it was before the changes the Git view shows, up to 10 MiB."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    try:
        safe_path = normalize_workspace_path(path)
    except WorkspacePathError as exc:
        raise typed_error(400, "invalid_path", str(exc)) from exc
    sandbox_manager, repositories = await _workspace_sandbox_manager(
        job_store, job, user, app_credentials
    )
    repositories.require_open(safe_path)
    mounts = repositories.git_mounts
    try:
        body = await sandbox_manager.git_file(
            _workspace_id(job),
            safe_path,
            job.get("base_sha"),
            **({"mounts": mounts} if mounts else {}),
        )
    except SandboxManagerError as exc:
        raise _workspace_read_error(exc, repositories) from exc
    return _file_response(body, safe_path)

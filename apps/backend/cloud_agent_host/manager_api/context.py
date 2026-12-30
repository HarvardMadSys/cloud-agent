"""What every Sandbox Manager router shares: its dependencies and request helpers."""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any, TypeVar

from fastapi import Depends, Header, HTTPException, Request

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec, RetainedChatLost
from cloud_agent_host.container.chat_sandbox_models import (
    RuntimeNotDownloaded,
    SandboxImageReplaced,
    SandboxRestoreFailed,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.driver_errors import (
    AgentChoiceRefused,
    DriverError,
    ForkPointTooFar,
    ForkPointUnknown,
    NativeSessionGone,
)
from cloud_agent_host.environment_preparation import EnvironmentPreparation, EnvironmentScriptFailed
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.operation_call import SandboxManagerCall
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.retained_workspace import NOT_BEGUN, SAVE_S, RetainedWorkspaceError
from cloud_agent_host.session_lifecycle import (
    CONFLICT_HEADER,
    MANAGER_NOT_READY,
    OWNER_READABLE_HEADER,
    RunsNotEnded,
    SessionBusy,
    SessionLeaseLost,
    conflict_refusal,
)
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_host.supervisor.workspace_copy import FilesNotCopied
from cloud_agent_shared import log_context
from cloud_agent_shared.contract.call import INVALID, UNAVAILABLE
from cloud_agent_shared.contract.manager_members import (
    BUSY,
    GONE,
    WORKSPACE_MISSING,
    ContainerChange,
)
from cloud_agent_shared.contract.manager_start import (
    AGENT_NOT_STARTED,
    RESTORE_FAILED,
    SIGN_IN_REQUIRED,
    CheckpointRead,
    ModelsListed,
    SignInNeeded,
    StagesHad,
)
from cloud_agent_shared.contract.manager_workspaces import RUNS_NOT_ENDED
from cloud_agent_shared.operation_profiling import PROFILING_CONTEXT_HEADER
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER, parse_start_fence
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.shared_protocol import SANDBOX_MANAGER_REFUSAL

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator, Mapping
    from concurrent.futures import Executor, ThreadPoolExecutor

    from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
    from cloud_agent_host.archive.sandbox_checkpoints import SandboxCheckpointStore
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.retained_backend import RetainedChatBackend
    from cloud_agent_host.ephemeral_sign_in import EphemeralSignInManager
    from cloud_agent_host.loops import HostLoops
    from cloud_agent_host.manager_api.calls import (
        _CommandSlots,
        _EndpointLifecycleCalls,
        _JoinedReads,
    )
    from cloud_agent_host.manager_api.models import SharedSandboxIdentityRequest
    from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
    from cloud_agent_host.manager_api.turn_suspensions import TurnSuspensions
    from cloud_agent_host.observe.sandbox_resources import SandboxResourceCollector
    from cloud_agent_host.sandbox_incidents import SandboxIncidents
    from cloud_agent_host.supervisor.sandbox_deletion_backup import SandboxDeletionBackupService
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
    from cloud_agent_shared.owner_requests import WorkspaceGate
    from cloud_agent_shared.sandbox_manager_wire import SharedMember
    from cloud_agent_shared.trajectory.stages import StageLog

logger = get_logger("cloud_agent_host.sandbox_manager")

_Result = TypeVar("_Result")

#: How long a file save waits for the one before it in its sandbox.
SAVE_WAIT_S = 10.0
#: What an owner reads in place of a terminal, workspace or fork failure's own text.
TERMINAL_UNAVAILABLE = "terminal is unavailable"
WORKSPACE_UNAVAILABLE = "workspace is unavailable"
FORK_FAILED = "chat could not be forked"
#: The failures whose own text is written for the owner, or fixed. Any other may quote Docker.
_OWNER_READABLE = (
    EnvironmentScriptFailed,
    NativeSessionGone,
    RetainedChatLost,
    RetainedWorkspaceError,
    RuntimeNotDownloaded,
    SandboxImageReplaced,
    SessionBusy,
    SessionLeaseLost,
    SubscriptionSignInRequired,
)
#: A fork also says that its turn could not be found, or not in time, or why its files were not
#: copied.
_FORK_READABLE = (*_OWNER_READABLE, FilesNotCopied, ForkPointTooFar, ForkPointUnknown)
#: A run also records why the agent refused what the owner chose for it.
_RUN_READABLE = (*_OWNER_READABLE, AgentChoiceRefused)
#: The most of a hidden failure's text one log record holds.
_LOGGED_REASON_CHARS = 2000


def authenticator(expected_token: str | None) -> Callable[..., Awaitable[None]]:
    """The dependency every route runs first: the caller holds the shared token.

    Its log lines then get the ids that the caller names, and the conversation of the path.
    """

    async def authenticate(
        request: Request, x_agent_workspace_token: str | None = Header(None)
    ) -> None:
        # A coroutine, so no request waits for a thread before its token is checked.
        # Bytes, not str: compare_digest raises TypeError for a non-ASCII str.
        if (
            not expected_token
            or not x_agent_workspace_token
            or not secrets.compare_digest(expected_token.encode(), x_agent_workspace_token.encode())
        ):
            raise HTTPException(status_code=401, detail=SANDBOX_MANAGER_REFUSAL)
        log_context.add(
            **log_context.read_header(request.headers.getlist(log_context.LOG_CONTEXT_HEADER))
        )
        path = request.path_params
        log_context.add(thread_id=path.get("thread_id") or path.get("workspace_id"))

    return authenticate


async def _start_fence(request: Request) -> int | None:
    return parse_start_fence(request.headers.get(START_FENCE_HEADER))


async def _profiling_context(request: Request) -> str | None:
    return request.headers.get(PROFILING_CONTEXT_HEADER)


#: The start fence a request's header names, or None without a valid one.
StartSeq = Annotated[int | None, Depends(_start_fence)]
#: The profiling selection a request inherits, unparsed: ``open_call`` validates it.
ProfilingContext = Annotated[str | None, Depends(_profiling_context)]


def owner_readable(exc: Exception) -> bool:
    """Whether the owner of a failed run may read a failure's whole message."""
    return isinstance(exc, _RUN_READABLE)


def supervisor_error(exc: Exception, *, safe_detail: str | None = None) -> HTTPException:
    """The status a supervisor failure answers with, its detail, and whether an owner may read it.

    A turn's runner records only a detail the answer marks as written for the owner.
    """
    answer = _translated(exc, safe_detail)
    if safe_detail is None and owner_readable(exc):
        answer.headers = {**(answer.headers or {}), OWNER_READABLE_HEADER: "1"}
    return answer


def _translated(exc: Exception, safe_detail: str | None) -> Refused:
    detail = str(exc) if safe_detail is None else safe_detail
    brief = str(exc)[:300] if safe_detail is None else safe_detail
    if isinstance(exc, SandboxRestoreFailed):
        # The chat is intact in its checkpoint; the caller hands the turn back.
        read = CheckpointRead.model_construct(checkpoint_valid=exc.checkpoint_valid)
        return Refused(RESTORE_FAILED, brief, read)
    if isinstance(exc, (RetainedChatLost, NativeSessionGone)):
        return Refused(GONE, detail)
    if isinstance(exc, RunsNotEnded):
        return Refused(RUNS_NOT_ENDED, detail, headers={CONFLICT_HEADER: BUSY.code})
    if isinstance(exc, (SessionBusy, SessionLeaseLost)):
        # Its code tells a caller which conflict it is, and so whether to ask again.
        conflict = conflict_refusal(exc)
        done = ContainerChange.model_construct(container_action=exc.container_action)
        return Refused(conflict, detail, done, headers={CONFLICT_HEADER: conflict.code})
    if isinstance(exc, (ValueError, EnvironmentScriptFailed)):
        return Refused(INVALID, detail)
    if isinstance(exc, SubscriptionSignInRequired):
        needed = SignInNeeded.model_construct(
            listed_models=exc.listed_models, sign_ins=exc.sign_ins
        )
        return Refused(SIGN_IN_REQUIRED, brief, needed)
    if isinstance(exc, DriverError) and exc.listed_models:
        listed = ModelsListed.model_construct(listed_models=exc.listed_models)
        return Refused(AGENT_NOT_STARTED, brief, listed)
    return Refused(UNAVAILABLE, brief)


@contextlib.contextmanager
def supervised(
    *translated: type[Exception],
    safe_detail: Callable[[Exception], str | None] | None = None,
) -> Iterator[None]:
    """Answer the ``translated`` failures of a supervisor call as :func:`supervisor_error` does.

    Any other failure passes through to the app's own handlers. ``safe_detail`` derives the
    detail where the failure's own message must not leave this process.
    """
    try:
        yield
    except translated as exc:
        raise supervisor_error(
            exc, safe_detail=None if safe_detail is None else safe_detail(exc)
        ) from exc


@contextlib.contextmanager
def with_stages(stages: StageLog) -> Iterator[None]:
    """Have the answer to a call that failed tell the stages it had, as its result would."""
    try:
        yield
    except HTTPException as refused:
        had = StagesHad.that_fit(stages.told())
        refused.headers = {**(refused.headers or {}), **had.headers()} or None
        raise


def terminal_error_detail(
    exc: Exception, *, secrets_by_name: Mapping[str, str] | None = None
) -> str | None:
    """The detail that replaces a terminal failure's own text, or None to keep that text.

    The owner reads a terminal's errors, so text that may quote Docker or the host goes to this
    host's log instead, with the values of ``secrets_by_name`` masked.
    """
    if isinstance(exc, _OWNER_READABLE):
        return None
    _log_hidden_cause("terminal", exc, SecretRedactor(secrets_by_name or {}))
    return TERMINAL_UNAVAILABLE


def workspace_error_detail(exc: Exception) -> str | None:
    """As :func:`terminal_error_detail`, for a request about a workspace's files or Git state."""
    if isinstance(exc, _OWNER_READABLE):
        return None
    _log_hidden_cause("workspace", exc, SecretRedactor({}))
    return WORKSPACE_UNAVAILABLE


def fork_error_detail(exc: Exception, *, secrets_by_name: Mapping[str, str]) -> str | None:
    """As :func:`terminal_error_detail`, for a fork, whose failure may quote the agent's CLI."""
    if isinstance(exc, _FORK_READABLE):
        return None
    _log_hidden_cause("fork", exc, SecretRedactor(secrets_by_name))
    return FORK_FAILED


def _log_hidden_cause(request: str, exc: Exception, redactor: SecretRedactor) -> None:
    logger.warning(
        "%s request failed: %s: %r",
        request,
        type(exc).__name__,
        redactor.head(str(exc), _LOGGED_REASON_CHARS),
        extra={"event": f"{request}_request_failed", "error_type": type(exc).__name__},
    )


def shared_spec(body: SharedSandboxIdentityRequest) -> ChatSandboxSpec:
    """The retained-container spec a group identity names."""
    return ChatSandboxSpec(
        thread_id=body.origin_thread_id,
        sandbox_id=body.sandbox_id,
        generation=body.generation,
        runtime_id=body.runtime_id,
        runtime_version=body.runtime_version,
        sandbox_image_digest=body.sandbox_image_digest,
        memory_limit=body.memory_limit,
        cpu_limit=body.cpu_limit,
        disk_limit_mib=body.disk_limit_mib,
        stop_timeout_s=body.stop_timeout_s,
        resident_slot_capacity=body.resident_slot_capacity,
    )


def shared_manifest(members: list[SharedMember]) -> list[SharedMemberManifest]:
    """The supervisor's manifest of a group's members."""
    return [SharedMemberManifest(**member.model_dump()) for member in members]


class SupervisorStart:
    """Start the shared supervisor's reconciliation once, after its archive policy is known."""

    def __init__(self, supervisor: SharedChatSessionSupervisor) -> None:
        self._supervisor = supervisor
        self._lock = threading.Lock()
        self._ready = threading.Event()

    def __call__(self) -> None:
        """Start reconciliation unless it has started already."""
        with self._lock:
            if self._ready.is_set():
                return
            self._supervisor.start()
            self._ready.set()

    @property
    def ready(self) -> bool:
        """Whether reconciliation has started."""
        return self._ready.is_set()


_MIB = 1024 * 1024


@dataclass(frozen=True)
class WorkspaceLimits:
    """The workspace file, download and command bounds, in the units their callers take."""

    file_write_bytes: int
    file_preview_bytes: int
    directory_entries: int
    download_mib: int
    command_timeout_s: float
    command_output_bytes: int

    @classmethod
    def from_settings(cls, settings: Mapping[str, float]) -> WorkspaceLimits:
        """Translate the applied admin values into byte counts and plain numbers."""
        return cls(
            file_write_bytes=int(settings["workspace_file_write_max_mib"]) * _MIB,
            file_preview_bytes=int(settings["workspace_file_preview_max_kib"]) * 1024,
            directory_entries=int(settings["workspace_directory_max_entries"]),
            download_mib=int(settings["workspace_download_max_mib"]),
            command_timeout_s=float(settings["workspace_command_timeout_s"]),
            command_output_bytes=int(settings["workspace_command_output_max_mib"]) * _MIB,
        )

    @property
    def download_bytes(self) -> int:
        """The largest workspace archive a download may send."""
        return self.download_mib * _MIB


@dataclass
class ManagerSettings:
    """The runtime limits applied now, and this host's own, fixed at startup."""

    local: dict[str, float]
    applied: dict[str, float] = field(init=False)
    workspace: WorkspaceLimits = field(init=False)

    def __post_init__(self) -> None:
        self.apply(dict(self.local))

    def apply(self, applied: dict[str, float]) -> None:
        """Replace the applied values and the workspace limits read from them, together."""
        workspace = WorkspaceLimits.from_settings(applied)
        self.applied = applied
        self.workspace = workspace


@dataclass
class ManagerContext:
    """The dependencies one sandbox manager app's routers share."""

    supervisor: SharedChatSessionSupervisor
    supervisor_start: SupervisorStart
    loops: HostLoops
    archive_controller: SandboxArchiveController | None
    retained_manager: ChatSandboxManager | None
    terminals: _TerminalManager
    turn_suspensions: TurnSuspensions
    ephemeral_sign_ins: EphemeralSignInManager
    endpoint_calls: _EndpointLifecycleCalls
    command_pool: ThreadPoolExecutor
    command_slots: _CommandSlots
    #: Owners' file and terminal requests. The programs of a sandbox decide how long one takes; on
    #: the loop's default executor they would hold up Stop and the health check.
    owner_pool: ThreadPoolExecutor
    owner_gate: WorkspaceGate
    #: Archive and restore calls. Each can wait minutes for the host's one capture slot; on the
    #: loop's default executor they would hold up Stop, and on ``container_pool`` turn starts.
    archive_pool: ThreadPoolExecutor
    #: Environment preparations, and the shorter steps that wait for a sandbox's own programs. A
    #: preparation can run its scripts for half an hour, and its cancel and Stop use the
    #: loop's default executor.
    preparation_pool: ThreadPoolExecutor
    step_gate: WorkspaceGate
    #: One file save of a sandbox at a time.
    save_gate: WorkspaceGate
    #: A turn's own steps, and reads of the host's containers. Docker can take half a minute to give
    #: up on one container; on the loop's default executor a few of them would hold up Stop and the
    #: health check.
    container_pool: ThreadPoolExecutor
    #: The reads a page or the control plane repeats, one at a time for each sandbox.
    joined_reads: _JoinedReads
    #: Requested group stops. One can wait for the capture slot behind every restore; on
    #: ``archive_pool`` waiting stops would keep the restores someone waits for from asking for it.
    stop_pool: ThreadPoolExecutor
    environment_preparation: EnvironmentPreparation
    settings: ManagerSettings
    incidents: SandboxIncidents
    #: The latest checkpoint receipt of each sandbox, None without the app's own archive.
    checkpoint_store: SandboxCheckpointStore | None
    deletion_backup: SandboxDeletionBackupService
    #: Set while the lifespan runs.
    resource_collector: SandboxResourceCollector | None = None
    #: The Docker data root the lifespan verified, when the host names one.
    retained_docker_data_root: str | None = None
    #: The tasks that resume terminals after a release of the workspace. The loop keeps no reference.
    later_resumes: set[asyncio.Task[None]] = field(default_factory=set)

    def require_shared_supervisor(self) -> SharedChatSessionSupervisor:
        """The supervisor, once a dynamic archive policy has let it start."""
        if self.archive_controller is not None and not self.supervisor_start.ready:
            raise HTTPException(
                status_code=503,
                detail=MANAGER_NOT_READY,
            )
        return self.supervisor

    async def supervisor_call(
        self,
        operation: Callable[[SharedChatSessionSupervisor], _Result],
        *translated: type[Exception],
        safe_detail: Callable[[Exception], str | None] | None = None,
        executor: Executor | None = None,
    ) -> _Result:
        """Run ``operation`` on the supervisor, once its archive policy lets it start.

        It runs on ``executor``, or the loop's default one, as a call shutdown refuses or waits
        for, and its ``translated`` failures answer as :func:`supervised` says. An operation that
        may ask Docker about a container needs an ``executor``.
        """
        supervisor = self.require_shared_supervisor()
        with supervised(*translated, safe_detail=safe_detail):
            return await self.endpoint_calls.run_on(executor, operation, supervisor)

    def retained_owner(self, workspace_id: str) -> SharedChatSessionSupervisor:
        """Resolve the only supported workspace shape: a shared chat member."""
        owner = self.require_shared_supervisor()
        if not workspace_id.startswith("athr_") or not owner.owns(workspace_id):
            raise Refused(WORKSPACE_MISSING, "shared chat workspace is not materialized")
        return owner

    def retained_operation(
        self,
        workspace_id: str,
        operation: Callable[[RetainedChatBackend, SandboxManagerCall], dict[str, Any]],
        *,
        call: SandboxManagerCall | None = None,
        start_seq: int | None = None,
        reads_only: bool = False,
    ) -> dict[str, Any]:
        """Open a workspace, run one operation, and answer its measurement ``call``.

        ``reads_only`` says that the operation leaves the workspace's files alone.
        """
        active = call or SandboxManagerCall()
        owner = self.retained_owner(workspace_id)
        token: str | None = None
        try:
            # A command the operation spawns stands on admission's proof of the group network,
            # so its clock must never be later than this one.
            admitted_from = time.monotonic()
            with active.stage("admission"):
                token, _ = owner.operation_opened(
                    workspace_id, start_seq=start_seq, reads_only=reads_only
                )
            retained = owner.backend(workspace_id, network_proved_at=admitted_from)
            return active.answer(operation(retained, active))
        except RetainedWorkspaceError as exc:
            raise Refused(exc.refusal, exc.message) from exc
        except (SandboxError, ValueError) as exc:
            raise supervisor_error(exc, safe_detail=workspace_error_detail(exc)) from exc
        finally:
            if token is not None:
                with contextlib.suppress(SandboxError):
                    owner.operation_closed(workspace_id, token)

    async def owner_command(
        self,
        workspace_id: str,
        operation: Callable[[RetainedChatBackend, SandboxManagerCall], dict[str, Any]],
        *,
        start_seq: int | None = None,
    ) -> dict[str, Any]:
        """Run an owner's workspace download or Git inspection on the command pool."""
        give_back = self.command_slots.take(workspace_id)

        def run() -> dict[str, Any]:
            try:
                return self.retained_operation(
                    workspace_id, operation, start_seq=start_seq, reads_only=True
                )
            finally:
                give_back()

        try:
            return await self.endpoint_calls.run_on(self.command_pool, run)
        except HTTPException:
            # Refused before the pool ran it; a second give-back changes nothing.
            give_back()
            raise

    async def owner_request(
        self, places: str, function: Callable[..., _Result], /, *args: Any, **kwargs: Any
    ) -> _Result:
        """Run an owner's file or terminal request on the owner pool.

        ``places`` is the workspace, a few of whose requests run at once while the others wait.
        """
        async with self.owner_gate.enter(places):
            return await self.endpoint_calls.run_on(self.owner_pool, function, *args, **kwargs)

    async def owner_save(
        self,
        workspace_id: str,
        save: Callable[[RetainedChatBackend, float], dict[str, Any]],
        *,
        start_seq: int | None = None,
    ) -> dict[str, Any]:
        """Run ``save`` when no other of its sandbox runs, with the time it has to end by.

        A waiting one holds no thread and none of the workspace's places, and is refused once it has
        waited too long: the page that asked gives up, and must not find its save done later.
        """
        until = time.monotonic() + SAVE_S
        scope = await self.endpoint_calls.run(self.keystroke_scope, workspace_id)
        limit = asyncio.timeout(SAVE_WAIT_S)
        try:
            async with limit, self.save_gate.enter(scope):
                limit.reschedule(None)
                return await self.owner_request(
                    workspace_id,
                    self.retained_operation,
                    workspace_id,
                    lambda retained, _call: save(retained, until),
                    start_seq=start_seq,
                )
        except TimeoutError as exc:
            if not limit.expired():
                raise
            raise Refused(UNAVAILABLE, NOT_BEGUN) from exc

    async def ordered_step(
        self, order: str, function: Callable[..., _Result], /, *args: Any, **kwargs: Any
    ) -> _Result:
        """Run a step that a sandbox takes one at a time anyway, on the preparation pool.

        The next one of the same ``order`` waits for it without a thread. Turns wait for these
        steps, so they stay out of the pool that owners' requests can fill.
        """
        async with self.step_gate.enter(order):
            return await self.endpoint_calls.run_on(
                self.preparation_pool, function, *args, **kwargs
            )

    async def resume_left_terminals(self, thread_id: str) -> None:
        """Resume the terminals for the turns of a chat that are done, if nothing is at work now.

        If something holds the workspace, this runs again when it is released. It fails no request:
        what cannot be resumed is left to the chat's next turn.
        """
        for turn in self.turn_suspensions.left(thread_id):
            try:
                await self.ordered_step(
                    turn.origin,
                    self.turn_suspensions.resume_left,
                    turn,
                    self.supervisor.turn_leases,
                    self._resume_left_later(thread_id),
                )
            except HTTPException as exc:
                logger.warning(
                    "shared_terminals_left_suspended thread_id=%s job_id=%s detail=%s",
                    thread_id,
                    turn.job_id,
                    exc.detail,
                )

    def _resume_left_later(self, thread_id: str) -> Callable[[], None]:
        """What starts :meth:`resume_left_terminals` on this loop, from any thread."""
        loop = asyncio.get_running_loop()

        async def resume() -> None:
            try:
                await self.resume_left_terminals(thread_id)
            except Exception:
                logger.exception("shared_terminals_later_resume_failed thread_id=%s", thread_id)

        def start() -> None:
            task = loop.create_task(resume())
            self.later_resumes.add(task)
            task.add_done_callback(self.later_resumes.discard)

        def released() -> None:
            # The loop may have ended with this process's work.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(start)

        return released

    def terminal_scope(self, workspace_id: str) -> str:
        """Map any member onto the one terminal namespace for its group.

        Every member's shell works in the group's single ``/workspace``, so a fork sibling must
        not keep writing through a PTY that another member's suspension did not reach.
        """
        owner = self.retained_owner(workspace_id)
        with supervised(SandboxError, safe_detail=terminal_error_detail):
            return owner.status(workspace_id).origin_thread_id

    def keystroke_scope(self, workspace_id: str) -> str:
        """The same namespace for a terminal's input and resize, from memory.

        The browser sends one per keystroke, which must not wait for a Docker inspect. A dead
        container has already ended its terminals, which refuse the keystroke themselves.
        """
        owner = self.retained_owner(workspace_id)
        with supervised(SandboxError, safe_detail=terminal_error_detail):
            return owner.backend(workspace_id).spec.thread_id

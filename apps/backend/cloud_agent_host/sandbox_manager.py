"""Internal sandbox manager for live agent workspaces.

This service is deliberately separate from the control plane, which authenticates workspace
owners: it can reach the host Docker daemon. Everything it runs executes inside the exact
retained chat container; no host workspace is mounted into either service.
"""

from __future__ import annotations

import argparse
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import uvicorn
from fastapi import Depends, FastAPI

from cloud_agent_host.archive.old_initial_uploads import remove_old_initial_uploads
from cloud_agent_host.archive.sandbox_archive_presigned import (
    PresignedS3ArchiveClient,
    RelayArchiveSigner,
)
from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
from cloud_agent_host.archive.sandbox_archives import safe_archive_error_type
from cloud_agent_host.archive.sandbox_checkpoints import (
    DEFAULT_CONTAINERD_CONTENT_DIR,
    SandboxCheckpointCapture,
    SandboxCheckpointStore,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.sandbox import (
    KATA_RUNTIME,
    ContainerBackend,
    build_backend_from_env,
)
from cloud_agent_host.container.sandbox_preflight import preflight
from cloud_agent_host.environment.environment_preparation import EnvironmentPreparation
from cloud_agent_host.ephemeral_sign_in import EphemeralSignInManager
from cloud_agent_host.logging_utils import configure_process_logging, get_logger
from cloud_agent_host.loops import HostLoops
from cloud_agent_host.manager_api.archives import ArchiveRoutes
from cloud_agent_host.manager_api.calls import (
    _CommandSlots,
    _EndpointLifecycleCalls,
    _JoinedReads,
)
from cloud_agent_host.manager_api.context import (
    ManagerContext,
    ManagerSettings,
    SupervisorStart,
    authenticator,
)
from cloud_agent_host.manager_api.errors import install_error_handlers
from cloud_agent_host.manager_api.routing import bind
from cloud_agent_host.manager_api.sandbox_incident_routes import (
    IncidentRoutes,
    sandbox_incidents_for,
)
from cloud_agent_host.manager_api.settings import SettingsRoutes
from cloud_agent_host.manager_api.shared_sessions import SharedSessionRoutes
from cloud_agent_host.manager_api.snapshots import SnapshotRoutes
from cloud_agent_host.manager_api.subscription_sign_ins import SubscriptionSignInRoutes
from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
from cloud_agent_host.manager_api.terminals import TerminalRoutes
from cloud_agent_host.manager_api.turn_suspensions import TurnSuspensions
from cloud_agent_host.manager_api.turns import TurnRoutes
from cloud_agent_host.manager_api.workspaces import WorkspaceRoutes
from cloud_agent_host.memory_room import MemoryProbe
from cloud_agent_host.observe.sandbox_resources import SandboxResourceCollector
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_host.supervisor.sandbox_deletion_backup import (
    DEFAULT_ARCHIVE_STATE_DIR,
    SandboxDeletionBackupService,
)
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_host.terminal_session import _TerminalLimits
from cloud_agent_shared.host_settings import (
    HOST_SETTINGS_BY_KEY,
    SANDBOX_MANAGER_SETTING_KEYS,
    HostSetting,
    default_values,
)
from cloud_agent_shared.log_context import RequestLogContext
from cloud_agent_shared.owner_requests import (
    MAX_OWNER_REQUESTS,
    MAX_OWNER_REQUESTS_PER_WORKSPACE,
    WorkspaceGate,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from contextlib import AbstractAsyncContextManager

    from cloud_agent_host.container.sandbox import SandboxBackend
    from cloud_agent_host.ephemeral_sign_in import EphemeralSignInRunner
    from cloud_agent_host.sandbox_incidents import SandboxIncidents

logger = get_logger(__name__)

_DEFAULT_SETTINGS = default_values(SANDBOX_MANAGER_SETTING_KEYS)
#: Clocks whose local value may be any positive number of seconds, also one an admin could not
#: set. It applies only until the runner pushes the host's saved settings.
_LOCAL_CLOCKS = frozenset({"terminal_idle_ttl_s", "terminal_hard_ttl_s", "chat_idle_timeout_s"})
#: A local value of these that is out of bounds stops the sandbox manager instead of falling back.
_CHECKED_LOCAL_COUNTS = frozenset({"terminal_max_sessions"})
#: Owner commands and Git inspection run on a pool of their own, which must not hold up turns'
#: lifecycle calls. One past either limit is refused: queued, it would outlast its caller.
MAX_WORKSPACE_COMMANDS = 16
MAX_WORKSPACE_COMMANDS_PER_WORKSPACE = 4
#: Environment preparations at once. Their threads only wait for execs, so this is well above the
#: turns a host runs; one past it queues.
MAX_ENVIRONMENT_PREPARATIONS = 64
#: Turns' own steps and reads of containers at once, of which a turn has one at a time.
MAX_CONTAINER_STEPS = 64
#: Requested group stops at once. The host has one capture slot for the checkpoints they take.
MAX_REQUESTED_STOPS = 8
#: How long an ending sandbox manager waits for open requests before it cuts them. A terminal's
#: stream has no end of its own, and the running sandboxes are stopped only after this wait.
OPEN_REQUESTS_TIMEOUT_S = 5


def _local_value(definition: HostSetting, raw: str) -> float | None:
    """This host's environment value ``raw`` for ``definition``, or None for its default.

    A clock or a checked count that is not usable stops the sandbox manager; any other setting
    falls back to its default.
    """
    if definition.key in _LOCAL_CLOCKS:
        seconds = float(raw)
        if seconds <= 0:
            raise ValueError(f"{definition.env} must be a positive number of seconds")
        return seconds
    if definition.key in _CHECKED_LOCAL_COUNTS:
        value = int(raw)
        if not definition.accepts(value):
            raise ValueError(
                f"{definition.env} must be between {definition.minimum} and {definition.maximum}"
            )
        return value
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if definition.accepts(value) else None


def _local_settings() -> dict[str, float]:
    """This host's own value for each setting, until the first authenticated settings push."""
    values: dict[str, float] = {
        key: float(default) if key in _LOCAL_CLOCKS else default
        for key, default in _DEFAULT_SETTINGS.items()
    }
    for key in SANDBOX_MANAGER_SETTING_KEYS:
        definition = HOST_SETTINGS_BY_KEY[key]
        raw = os.environ.get(definition.env)
        value = _local_value(definition, raw) if raw else None
        if value is not None:
            values[key] = value
    return values


def _archive_state_dir() -> Path:
    """The archive state directory, the sandbox manager's alone: no sandbox mounts it."""
    return Path(os.environ.get("AGENT_SANDBOX_ARCHIVE_STATE_DIR") or DEFAULT_ARCHIVE_STATE_DIR)


def _archive_parts(
    retained_manager: ChatSandboxManager, *, token: str, incidents: SandboxIncidents
) -> tuple[SandboxArchiveController, SandboxCheckpointStore]:
    """The archive controller this app uses, and the checkpoint store it built for it.

    The control plane signs its S3 requests, asked through this host's archive relay with the
    sandbox manager's own ``token``.
    """
    state_dir = _archive_state_dir()
    checkpoint_store = SandboxCheckpointStore(state_dir / "checkpoints")
    checkpoint_capture = SandboxCheckpointCapture(
        docker_binary=retained_manager.backend.docker_binary,
        spool_dir=state_dir / "checkpoint-spool",
        store=checkpoint_store,
        # With containerd's content store mounted read-only, a checkpoint copies only its new
        # layer; without it, the capture streams the whole image.
        content_dir=Path(
            os.environ.get("AGENT_CONTAINERD_CONTENT_DIR") or DEFAULT_CONTAINERD_CONTENT_DIR
        ),
    )
    controller = SandboxArchiveController(
        retained_manager,
        namespace=retained_manager.backend.sandbox_namespace,
        s3_client=PresignedS3ArchiveClient(RelayArchiveSigner(token=token)),
        checkpoint_capture=checkpoint_capture,
        on_unarchived=incidents.observe_unarchived,
    )
    return controller, checkpoint_store


def _shared_supervisor(
    injected: SharedChatSessionSupervisor | None,
    retained_manager: ChatSandboxManager | None,
    *,
    idle_timeout_s: float,
    archive_controller: SandboxArchiveController | None,
    loops: HostLoops,
) -> SharedChatSessionSupervisor:
    """The supervisor this app serves, holding the app's archive policy."""
    if injected is None:
        if retained_manager is None or archive_controller is None:
            raise ValueError("shared-live chat sandboxes require the container or kata backend")
        return SharedChatSessionSupervisor(
            retained_manager,
            idle_timeout_s=idle_timeout_s,
            archive_policy=ControllerArchivePolicy(archive_controller),
            memory=MemoryProbe(kata=retained_manager.backend.runtime == KATA_RUNTIME),
            loops=loops,
        )
    if archive_controller is not None and injected.archive_policy != ControllerArchivePolicy(
        archive_controller
    ):
        # Clean stops would otherwise never reach the archive this app starts and closes.
        raise ValueError("an injected shared supervisor must hold the sandbox archive policy")
    return injected


def _lifespan(
    sandbox: SandboxBackend, context: ManagerContext
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Start the app's dependencies in order, and stop them in reverse."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        preflight(sandbox)
        expected_docker_root = (os.environ.get("AGENT_RETAINED_DOCKER_DATA_ROOT") or "").strip()
        if expected_docker_root:
            if context.retained_manager is None:
                raise ValueError("retained DockerRootDir validation requires a container backend")
            context.retained_docker_data_root = context.retained_manager.require_docker_data_root(
                expected_docker_root
            )
        archive_controller = context.archive_controller
        archive_started = False
        terminals_started = False
        resource_collector: SandboxResourceCollector | None = None
        try:
            # A replacement sandbox manager cannot reattach a previous one's Docker execs:
            # reconciliation stops each running group it discovers for the first time.
            if archive_controller is not None:
                if context.retained_manager is not None:
                    remove_old_initial_uploads(
                        _archive_state_dir(),
                        namespace=context.retained_manager.backend.sandbox_namespace,
                    )
                archive_controller.start()
                archive_started = True
            else:
                # With archives, reconciliation, which can stop and release containers, waits
                # until the runner delivers the database's archive policy: it says whether a stop
                # gets a checkpoint.
                context.supervisor_start()
            context.terminals.start()
            context.ephemeral_sign_ins.start()
            terminals_started = True
            resource_collector = SandboxResourceCollector(
                on_reading=context.incidents.observe_reading
            )
            resource_collector.start()
            context.incidents.start()
            context.resource_collector = resource_collector
            yield
        finally:
            await _shut_down(
                context,
                archive_started=archive_started,
                terminals_started=terminals_started,
                resource_collector=resource_collector,
            )

    return lifespan


async def _shut_down(
    context: ManagerContext,
    *,
    archive_started: bool,
    terminals_started: bool,
    resource_collector: SandboxResourceCollector | None,
) -> None:
    """Stop what the lifespan started, each step attempted whatever the last one did."""
    cleanup_failures: list[tuple[str, str]] = []

    def cleanup(name: str, function: Callable[[], None]) -> None:
        try:
            function()
        except Exception as exc:
            error_type = safe_archive_error_type(exc)
            logger.error(
                "sandbox manager shutdown cleanup failed",
                extra={
                    "event": "sandbox_manager_cleanup_failed",
                    "component": name,
                    "error_type": error_type,
                },
            )
            # Raising from the provider's exception would make its raw message and complete
            # cause chain visible again.
            cleanup_failures.append((name, error_type))

    if context.archive_controller is not None:
        # The next manager takes them from their records; until then only their chats wait.
        cleanup("checkpoints_left", context.archive_controller.leave_checkpoints)
    cleanup("deletion_transfers", context.deletion_backup.end_transfers)
    if context.supervisor_start.ready:
        cleanup("waiting_stops", context.supervisor.refuse_waiting_stops)
    # A canceled request still owns its executor call: drain every admitted mutation first.
    await context.endpoint_calls.seal_and_wait()
    cleanup("command_pool", lambda: context.command_pool.shutdown(wait=False))
    cleanup("owner_pool", lambda: context.owner_pool.shutdown(wait=False))
    cleanup("archive_pool", lambda: context.archive_pool.shutdown(wait=False))
    cleanup("preparation_pool", lambda: context.preparation_pool.shutdown(wait=False))
    cleanup("container_pool", lambda: context.container_pool.shutdown(wait=False))
    cleanup("stop_pool", lambda: context.stop_pool.shutdown(wait=False))
    context.resource_collector = None
    if resource_collector is not None:
        cleanup("resource_collector", resource_collector.close)
    cleanup("incidents", context.incidents.close)
    if terminals_started:
        cleanup("ephemeral_sign_ins", context.ephemeral_sign_ins.close)
        cleanup("terminals", context.terminals.close)
    if context.supervisor_start.ready:
        supervisor = context.supervisor
        if context.archive_controller is not None:
            # Before any checkpoint: the time this process has can end during one.
            cleanup("shared_sandbox_stop_running", supervisor.stop_running_for_shutdown)
            cleanup("shared_supervisor_quiesce", supervisor.quiesce)
            cleanup(
                "shared_sandbox_stop_all",
                supervisor.stop_all_for_shutdown,
            )
        cleanup("shared_supervisor", supervisor.close)
    if context.retained_manager is not None:
        # Whatever census channel the supervisor's close left would outlive the manager.
        cleanup("census_channels", context.retained_manager.close_census_channels)
    if archive_started:
        assert context.archive_controller is not None
        cleanup("sandbox_archive_service", context.archive_controller.close)
    if cleanup_failures:
        component, error_type = cleanup_failures[0]
        safe_cause = RuntimeError(f"{component} cleanup failed ({error_type})")
        raise RuntimeError("sandbox manager shutdown cleanup failed") from safe_cause


def create_app(
    *,
    backend: SandboxBackend | None = None,
    token: str | None = None,
    shared_session_supervisor: SharedChatSessionSupervisor | None = None,
    sandbox_archive_controller: SandboxArchiveController | None = None,
    ephemeral_sign_in_runner: EphemeralSignInRunner | None = None,
) -> FastAPI:
    """Create the internal sandbox manager app with injectable dependencies for tests."""
    sandbox = backend or build_backend_from_env(keep_network_helper=True)
    expected_token = (
        token if token is not None else os.environ.get("AGENT_SANDBOX_MANAGER_TOKEN", "")
    )
    # Bootstrap values only: the first authenticated settings push replaces every one of them.
    local_settings = _local_settings()
    idle_ttl_s = local_settings["terminal_idle_ttl_s"]
    hard_ttl_s = local_settings["terminal_hard_ttl_s"]
    max_sessions = int(local_settings["terminal_max_sessions"])
    retained_manager = (
        ChatSandboxManager(sandbox) if isinstance(sandbox, ContainerBackend) else None
    )
    incidents = sandbox_incidents_for(lambda: shared_supervisor, retained_manager)
    archive_controller, checkpoint_store = sandbox_archive_controller, None
    if archive_controller is None and retained_manager is not None:
        archive_controller, checkpoint_store = _archive_parts(
            retained_manager, token=expected_token, incidents=incidents
        )
    loops = HostLoops()
    shared_supervisor = _shared_supervisor(
        shared_session_supervisor,
        retained_manager,
        idle_timeout_s=local_settings["chat_idle_timeout_s"],
        archive_controller=archive_controller,
        loops=loops,
    )
    terminals = _TerminalManager(
        idle_ttl_s=idle_ttl_s,
        hard_ttl_s=hard_ttl_s,
        max_sessions=max_sessions,
        loops=loops,
    )
    ephemeral_sign_ins = EphemeralSignInManager(
        retained_manager=retained_manager,
        runner=ephemeral_sign_in_runner,
        loops=loops,
    )
    endpoint_calls = _EndpointLifecycleCalls()
    context = ManagerContext(
        supervisor=shared_supervisor,
        supervisor_start=SupervisorStart(shared_supervisor),
        loops=loops,
        archive_controller=archive_controller,
        retained_manager=retained_manager,
        terminals=terminals,
        turn_suspensions=TurnSuspensions(terminals),
        ephemeral_sign_ins=ephemeral_sign_ins,
        endpoint_calls=endpoint_calls,
        command_pool=ThreadPoolExecutor(
            max_workers=MAX_WORKSPACE_COMMANDS, thread_name_prefix="workspace-command"
        ),
        command_slots=_CommandSlots(
            total=MAX_WORKSPACE_COMMANDS, per_workspace=MAX_WORKSPACE_COMMANDS_PER_WORKSPACE
        ),
        owner_pool=ThreadPoolExecutor(
            max_workers=MAX_OWNER_REQUESTS, thread_name_prefix="owner-request"
        ),
        owner_gate=WorkspaceGate(MAX_OWNER_REQUESTS_PER_WORKSPACE),
        # Sized as the loop's default executor is.
        archive_pool=ThreadPoolExecutor(thread_name_prefix="sandbox-archive"),
        preparation_pool=ThreadPoolExecutor(
            max_workers=MAX_ENVIRONMENT_PREPARATIONS,
            thread_name_prefix="environment-preparation",
        ),
        step_gate=WorkspaceGate(1),
        save_gate=WorkspaceGate(1),
        container_pool=ThreadPoolExecutor(
            max_workers=MAX_CONTAINER_STEPS, thread_name_prefix="container-step"
        ),
        joined_reads=_JoinedReads(endpoint_calls),
        stop_pool=ThreadPoolExecutor(
            max_workers=MAX_REQUESTED_STOPS, thread_name_prefix="sandbox-stop"
        ),
        environment_preparation=EnvironmentPreparation(),
        settings=ManagerSettings(local_settings),
        incidents=incidents,
        checkpoint_store=checkpoint_store,
        deletion_backup=SandboxDeletionBackupService(shared_supervisor),
    )
    # Every route checks the token first, so one added later fails closed. Schema and docs
    # routes would be served outside that dependency.
    app = FastAPI(
        title="Agent sandbox manager",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_lifespan(sandbox, context),
        dependencies=[Depends(authenticator(expected_token))],
    )
    install_error_handlers(app)
    # The routers' one registry, here for tests and diagnostics to reach.
    app.state.context = context
    applied_settings = context.settings.applied
    terminals.configure(
        idle_ttl_s=idle_ttl_s,
        hard_ttl_s=hard_ttl_s,
        max_sessions=max_sessions,
        max_sessions_per_workspace=int(applied_settings["terminal_max_sessions_per_workspace"]),
        limits=_TerminalLimits.from_settings(applied_settings),
    )
    if retained_manager is not None:
        # Only this process may skip a guest's network rewrite.
        retained_manager.network.guest_resync.configure(
            float(applied_settings["kata_guest_network_resync_s"])
        )
    for routes in (
        IncidentRoutes(context),
        SettingsRoutes(context),
        SharedSessionRoutes(context),
        SnapshotRoutes(context),
        ArchiveRoutes(context),
        TurnRoutes(context),
        WorkspaceRoutes(context),
        TerminalRoutes(context),
        SubscriptionSignInRoutes(context),
    ):
        bind(app.router, routes)
    app.add_middleware(RequestLogContext)
    return app


def main(argv: list[str] | None = None) -> int:
    """Run the sandbox manager on the private Compose network."""
    configure_process_logging()
    parser = argparse.ArgumentParser(description="Serve durable agent workspaces.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8092)
    args = parser.parse_args(argv)
    app = create_app()
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_config=None,  # Its lines keep this process's handler.
        log_level="info",
        proxy_headers=False,
        timeout_graceful_shutdown=OPEN_REQUESTS_TIMEOUT_S,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

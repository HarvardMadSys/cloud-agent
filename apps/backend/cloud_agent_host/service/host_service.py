"""The host service: enrollment, host heartbeats, the claim loop, and draining.

One process per machine. It claims a turn only while it is under its limit and
hands each one to a child process of its own. On SIGTERM it stops claiming and
waits for its children.
"""

from __future__ import annotations

import contextlib
import os
import random
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.claimed_job import ClaimedJob, ClaimUnreachable
from cloud_agent_host.container.sandbox import (
    KATA_RUNTIME,
    ContainerBackend,
    SandboxBackend,
    SandboxError,
    build_backend_from_env,
)
from cloud_agent_host.control_plane_client import keepalive_client
from cloud_agent_host.environment_tests import EnvironmentTestWorker
from cloud_agent_host.host_capacity import (
    HostCapacityCollector,
    build_storage_probe,
    capacity_enabled,
)
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.loops import HostLoops
from cloud_agent_host.measurement_delivery import DELIVERY_HANDOFF_DRAIN_S
from cloud_agent_host.memory_room import (
    MemoryProbe,
    MemoryRoom,
    new_sandbox_memory_error,
    no_new_sandbox,
)
from cloud_agent_host.runtime_downloads import (
    DEFAULT_DOWNLOAD_NETWORK,
    ENV_RUNTIME_DOWNLOAD_NETWORK,
    ENV_RUNTIME_REGISTRY_URL,
    RuntimeDownloads,
)
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
    sandbox_manager_from_env,
)
from cloud_agent_host.service import incident_relay
from cloud_agent_host.service.enrollment import (
    DRAINING_STATUS,
    BeatReport,
    HostHeartbeat,
    ensure_enrolled,
)
from cloud_agent_host.service.host_capabilities import (
    _environment_host_capabilities,
    _shared_live_deployment_ready,
    _shared_live_host_capabilities,
    _shared_live_ready_file,
    claim_attestation,
)
from cloud_agent_host.service.host_control import (
    ClaimRefusals,
    WorkWait,
    claim_payload,
    release_turn,
    wait_for_work,
)
from cloud_agent_host.service.host_runtime import (
    LAUNCH_STARTED,
    LAUNCH_UNCERTAIN,
    LaunchResult,
    TurnPool,
    default_slots,
    requested_slots,
)
from cloud_agent_host.service.local_settings import _runner_local_settings, low_storage_error
from cloud_agent_host.service.measurement_sender import enqueue_delivery
from cloud_agent_host.service.profiling_policy import ProfilingPolicySync
from cloud_agent_host.service.retained_sandbox_stop import RetainedSandboxStopWorker
from cloud_agent_host.service.runner_stop import (
    STOPPING as _STOPPING,
    drain_on_sigterm as _drain_on_sigterm,
    stay_down as _stay_down,
)
from cloud_agent_host.service.runtime_qualification import HostQualification
from cloud_agent_host.service.runtime_settings import RuntimeSettings, SandboxArchiveRuntimeSettings
from cloud_agent_host.service.turn_launch import CLAIM_KEY, TurnSpare, spawn_turn
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.host_loops import RUNNER_LOOPS, HostLoopReport
from cloud_agent_shared.log_context import bind
from cloud_agent_shared.sandbox_manager_wire import heartbeat_members
from cloud_agent_shared.sandbox_resources import parse_sandbox_resource_sample
from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_CAPABILITY
from cloud_agent_shared.trajectory.stages import CLAIM, StageLog

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from cloud_agent_host.service.enrollment import HostIdentity

logger = get_logger("cloud_agent_host.runner")

#: One attempt's startup, from the claim request to the prompt's handover; the
#: name an experiment lists in its run descriptor's ``operations``.
STARTUP_OPERATION = "attempt.startup"


def _jittered(interval_s: float) -> float:
    """A random half to all of ``interval_s``, so hosts released together claim apart."""
    return interval_s * random.uniform(0.5, 1.0)


class _WorkWaiter:
    """Parks an idle host until the control plane says the queue changed.

    Each wait passes the token the previous one returned, so anything queued since
    the claim that found nothing answers it at once. :attr:`answer` is the last
    wait's answer; ``None`` before the first and after one that failed.
    """

    def __init__(self, *, base_url: str, interval_s: float, client: httpx.Client) -> None:
        self._base_url = base_url
        self._interval_s = interval_s
        self._client = client
        self.answer: WorkWait | None = None

    def wait(self, host_credential: str) -> None:
        """Return when the host should claim again."""
        if self._interval_s <= 0:
            time.sleep(self._interval_s)
            return
        interval_s = _jittered(self._interval_s)
        try:
            self.answer = wait_for_work(
                base_url=self._base_url,
                host_credential=host_credential,
                since=None if self.answer is None else self.answer.token,
                timeout_s=interval_s,
                client=self._client,
            )
        except Exception as exc:
            self.answer = None
            logger.warning(
                "agent_work_wait_failed",
                extra={"event": "agent_work_wait_failed", "error": str(exc)[:300]},
            )
            time.sleep(interval_s)


#: How long the heartbeat thread waits on the sandbox manager. One that is busy or
#: restarting costs a beat its observation or its cleanup, never the beat.
_HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S = 10.0
#: How long one reading of the sandbox storage may take before the beats report that it hangs.
STORAGE_ANSWER_S = 60.0
#: How long the first beat waits for the first reading.
FIRST_STORAGE_ANSWER_S = 5.0


#: Why a host claims nothing while its sandbox manager gives no answer.
SANDBOX_MANAGER_AWAY = "the sandbox manager is not ready, so this host claims no turn"


class _HostBeatSandboxManager:
    """The sandbox manager client of the heartbeat and the claim loop, built at first use and kept.

    One client, since each build parses the CA bundle and can outlive its close
    until a full garbage collection.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client: SandboxManagerClient | None = None
        self._calls = 0
        self._closed = False
        #: What it said of its loops at the last beat; empty when it gave no answer.
        self.loops: HostLoopReport = {}

    @contextlib.contextmanager
    def client(self) -> Iterator[SandboxManagerClient]:
        """The client, built now if there is none yet; ``SandboxError`` if there can be none."""
        with self._lock:
            if self._closed:
                raise SandboxError("the host service is stopping")
            if self._client is None:
                self._client = sandbox_manager_from_env(
                    timeout=_HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S
                )
            client = self._client
            self._calls += 1
        try:
            yield client
        finally:
            with self._lock:
                self._calls -= 1
                last = self._closed and not self._calls
                if last:
                    self._client = None
            if last:
                client.close()

    def close(self) -> None:
        """Close the client now, or as the call in flight returns: a beat can outlive the stop."""
        with self._lock:
            self._closed = True
            if self._calls:
                return
            client, self._client = self._client, None
        if client is not None:
            client.close()


def _retained_sandbox_heartbeat_rows(
    sandbox_manager: _HostBeatSandboxManager,
) -> list[dict[str, Any]] | None:
    """Every retained group as the sandbox manager lists it, or ``None`` when not observed.

    ``None`` must never be confused with an authoritative empty list.
    """
    sandbox_manager.loops = {}
    try:
        with sandbox_manager.client() as client:
            incident_relay.confirm(client)
            rows, sandbox_manager.loops = client.observe()
        observations: list[dict[str, Any]] = []
        now = time.monotonic()
        for row in rows:
            members = heartbeat_members(
                item for item in row.get("members") or [] if isinstance(item, dict)
            )
            activation_generation = int(row["activation_generation"])
            running = bool(row["running"])
            active = bool(row.get("group_busy")) or int(row.get("terminal_count") or 0) > 0
            active = active or int(row.get("operation_count") or 0) > 0
            active = active or bool(row.get("workspace_suspended"))
            deadline = row.get("idle_deadline_monotonic")
            # A generation-zero running entry with no local deadline was just
            # reconstructed after a sandbox manager restart, so its empty token
            # set is no proof of idleness. Reported as unknown, the control plane
            # installs one recovery deadline that later beats cannot extend.
            activity_known = activation_generation > 0 or active or deadline is not None
            idle_remaining = None
            if activity_known and deadline is not None:
                idle_remaining = max(0.0, float(deadline) - now)
            resource_usage = parse_sandbox_resource_sample(row.get("resource_usage"))
            terminal_count = row.get("terminal_count")
            if (
                isinstance(terminal_count, bool)
                or not isinstance(terminal_count, int)
                or terminal_count < 0
                or terminal_count > 4096
            ):
                terminal_count = None
            observations.append(
                {
                    "thread_id": str(row["thread_id"]),
                    "sandbox_id": str(row["sandbox_id"]),
                    "container_id": str(row["container_id"]),
                    "generation": int(row["generation"]),
                    "activation_generation": activation_generation,
                    "running": running,
                    "activity_active": active if activity_known else None,
                    "idle_remaining_seconds": idle_remaining,
                    "terminal_count": terminal_count,
                    "resource_usage": None
                    if resource_usage is None
                    else resource_usage.model_dump(),
                    "members": members,
                    "checkpoint": (
                        row.get("checkpoint") if isinstance(row.get("checkpoint"), dict) else None
                    ),
                    # Carried, and so confirmed, only by the beat that sends it.
                    "incidents": incident_relay.listed(row),
                }
            )
        return observations
    except (KeyError, TypeError, ValueError, SandboxError, SandboxManagerError) as exc:
        logger.warning(
            "retained sandbox observation unavailable: %s",
            exc,
            extra={
                "event": "agent_sandbox_observation_failed",
                "error_type": type(exc).__name__,
            },
        )
        return None


def _stop_retained_sandboxes(commands: list[dict[str, Any]]) -> None:
    """Apply one worker batch of durable settled-idle stop commands."""
    client: SandboxManagerClient | None = None
    try:
        client = sandbox_manager_from_env()
        for command in commands:
            try:
                client.stop_shared_idle(
                    str(command["thread_id"]),
                    generation=int(command["generation"]),
                    activation_generation=int(command["activation_generation"]),
                    reason=str(command.get("reason") or "idle"),
                    member_activation_generations=command.get("member_activation_generations"),
                )
            except (KeyError, TypeError, ValueError, SandboxManagerError) as exc:
                # A racing acquire makes a command stale; the next heartbeat decides again.
                logger.warning(
                    "retained idle stop was not applied: %s",
                    exc,
                    extra={
                        "event": "agent_idle_stop_not_applied",
                        "thread_id": command.get("thread_id"),
                        "generation": command.get("generation"),
                        "activation_generation": command.get("activation_generation"),
                        "error_type": type(exc).__name__,
                    },
                )
    except (SandboxError, SandboxManagerError) as exc:
        logger.warning(
            "retained idle stop unavailable: %s",
            exc,
            extra={"event": "agent_idle_stops_failed", "error_type": type(exc).__name__},
        )
    finally:
        if client is not None:
            client.close()


def _handle_host_residencies_lost(
    lost: list[dict[str, Any]], sandbox_manager: _HostBeatSandboxManager
) -> None:
    """Fence supervisor-owned shared members whose renewable grant was lost.

    On the heartbeat thread, so bounded: a member left for now is named again by a
    later beat.
    """
    deadline = time.monotonic() + _HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S
    try:
        with sandbox_manager.client() as client:
            shared_members = {
                str(member.get("thread_id"))
                for row in client.list()
                for member in row.get("members") or []
                if isinstance(member, dict) and member.get("thread_id")
            }
            for item in lost:
                thread_id = str(item.get("thread_id") or "")
                generation = item.get("generation")
                if thread_id not in shared_members or not isinstance(generation, int):
                    continue
                if time.monotonic() >= deadline:
                    break
                with contextlib.suppress(SandboxManagerError):
                    client.shared_residency_lost(thread_id, generation=generation)
    except (SandboxError, SandboxManagerError) as exc:
        logger.warning(
            "shared residency cleanup unavailable: %s",
            exc,
            extra={"event": "agent_residency_cleanup_failed", "error_type": type(exc).__name__},
        )


def _sandbox_manager_url_from_env() -> str | None:
    """This host's sandbox manager address, as the control plane will reach it.

    ``AGENT_SANDBOX_MANAGER_URL`` is how this runner reaches it, a compose service
    name that resolves nowhere else; ``AGENT_SANDBOX_MANAGER_ADVERTISE_URL``
    overrides it for a control plane on another machine.
    """
    advertised = (os.environ.get("AGENT_SANDBOX_MANAGER_ADVERTISE_URL") or "").strip()
    if advertised:
        return advertised
    return (os.environ.get("AGENT_SANDBOX_MANAGER_URL") or "").strip() or None


def _start_host_capacity_collector(backend: SandboxBackend) -> HostCapacityCollector | None:
    """Start sampling this host's load, or return ``None`` when disabled."""
    if not capacity_enabled():
        logger.info(
            "agent_host_capacity_disabled",
            extra={"event": "agent_host_capacity_disabled"},
        )
        return None
    collector = HostCapacityCollector(
        # The namespace the sandbox manager stamps on every container it creates,
        # so a sibling deployment's containers are never counted.
        namespace=getattr(backend, "sandbox_namespace", "") or "",
        docker_binary=getattr(backend, "docker_binary", "docker"),
        storage_probe=build_storage_probe(),
    )
    collector.start()
    return collector


def _attest_host(
    backend: SandboxBackend, *, host: str | None, own_launcher: bool
) -> tuple[HostQualification | None, dict[str, Any], str, int]:
    """Prove this host can serve, before it enrolls: its runtime, stamp, name and limit.

    Its children inherit the runtime verdict rather than each booting a probe
    guest. A host given its own launcher runs no qualification.
    """
    qualification = (
        HostQualification(backend, renew_network=True)
        if isinstance(backend, ContainerBackend) and not own_launcher
        else None
    )
    if qualification is not None and qualification.refresh():
        qualification.backend.check_network()
    else:
        backend.preflight()

    stamp = backend.version_stamp()
    capabilities = _shared_live_host_capabilities(backend, stamp)
    if SHARED_SANDBOX_CAPABILITY not in capabilities:
        raise RuntimeError(
            "this runner cannot attest shared-sandbox-v1; verify the container "
            "backend, sandbox manager URL/token, AGENT_HOST_SLOTS, image labels, "
            "runtime pins, and live-session driver capabilities"
        )
    if not (os.environ.get("AGENT_DEPLOYMENT_SHA") or "").strip():
        raise RuntimeError(
            "shared-live sandbox execution requires AGENT_DEPLOYMENT_SHA; "
            "sandbox_host.sh manages it together with the ready marker"
        )
    if not host:
        raise RuntimeError(
            "shared-live sandbox execution requires AGENT_RUNNER_HOST; every turn "
            "this machine runs reports the same enrolled host name"
        )
    try:
        host_default = default_slots()
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    return qualification, stamp, host, host_default


@dataclass(frozen=True)
class _HostConfig:
    """What this host was started with, once every prerequisite has been checked."""

    base_url: str
    worker_id: str
    backend: SandboxBackend
    host: str
    #: Served until an operator's number replaces it.
    host_default: int
    tick_s: float


@dataclass
class _HostStatus:
    """What the claim loop changes and the heartbeat thread reads on every beat."""

    #: Replaced when a qualification refresh changes what this host can run.
    stamp: dict[str, Any]
    #: Held across beats, so an unreachable control plane changes nothing.
    limit: int
    #: Reads how much memory is left for sandboxes.
    memory: MemoryProbe = field(default_factory=lambda: MemoryProbe(kata=False))
    qualification_error: str = ""
    #: Why the storage has no room for a new sandbox, and which memory has none, as last measured.
    storage_error: str = ""
    memory_short: MemoryRoom | None = None
    #: Why this host claims nothing while its sandbox manager is away, or ``""``.
    sandbox_manager_error: str = ""
    #: When the reading of the storage began that has not ended yet, by the monotonic clock.
    reading_storage_since: float | None = None
    #: Whether a reading has ended. The first beat waits for one, so any beat before that tells
    #: of a hang.
    storage_read: bool = False

    @property
    def new_sandbox_error(self) -> str:
        """Why this host takes no turn that needs a new sandbox, or ``""``."""
        room = self.memory_short
        memory_error = "" if room is None else new_sandbox_memory_error(room)
        return " ".join(filter(None, (self.storage_error, memory_error)))

    def image_error(self) -> str:
        """Why this host claims nothing while its sandbox image could not be read, or ``""``."""
        # Empty for a failed read. A stamp that does not report the image leaves the key out.
        if self.stamp.get("sandbox_image_digest") != "":
            return ""
        return "the sandbox image could not be inspected, so this host claims no turn"

    def storage_hang(self) -> str:
        """Why this host claims nothing while its storage does not answer, or ``""``."""
        since = self.reading_storage_since
        if since is None or (self.storage_read and time.monotonic() - since < STORAGE_ANSWER_S):
            return ""
        return "the file system of the sandbox storage does not answer, so this host claims no turn"


def _launch_error(status: _HostStatus, turns: TurnPool) -> str:
    """Why this host claims nothing although it has room, or ``""``."""
    return (
        status.qualification_error
        or status.image_error()
        or status.sandbox_manager_error
        or turns.launch_error
        or status.storage_hang()
    )


def _turn_pool(
    config: _HostConfig,
    qualification: HostQualification | None,
    launcher: Callable[[dict[str, Any]], LaunchResult] | None,
) -> tuple[TurnSpare, TurnPool]:
    """The turns this host runs, and the child it keeps ready for the next one."""
    spare = TurnSpare(
        base_url=config.base_url,
        worker_id=config.worker_id,
        host=config.host,
    )
    launch = launcher or (
        lambda payload: spawn_turn(
            payload,
            base_url=config.base_url,
            worker_id=str(payload.get("_worker_id") or config.worker_id),
            host=config.host,
            qualification=qualification,
            spare=spare,
        )
    )
    return spare, TurnPool(launch=launch)


def _admin_settings(
    config: _HostConfig, services: contextlib.ExitStack
) -> tuple[RuntimeSettings, SandboxArchiveRuntimeSettings]:
    """The settings an admin controls, each relayed to this host's sandbox manager."""
    try:
        settings_sandbox_manager: SandboxManagerClient | None = sandbox_manager_from_env()
    except Exception:
        settings_sandbox_manager = None
    if settings_sandbox_manager is not None:
        services.callback(settings_sandbox_manager.close)
    runtime_settings = RuntimeSettings(
        _runner_local_settings(),
        sandbox_manager=None
        if settings_sandbox_manager is None
        else settings_sandbox_manager.apply_host_settings,
    )
    archive_settings = SandboxArchiveRuntimeSettings(
        None
        if settings_sandbox_manager is None
        else settings_sandbox_manager.apply_sandbox_archive_settings
    )
    return runtime_settings, archive_settings


def _install_profiling_policy(
    config: _HostConfig, identity: HostIdentity, services: contextlib.ExitStack
) -> ProfilingPolicySync | None:
    """Sync this process's profiling policy, or ``None`` when that cannot be set up."""
    try:
        sandbox_manager_client: SandboxManagerClient | None = sandbox_manager_from_env()
    except Exception:
        sandbox_manager_client = None
        logger.info(
            "agent_profiling_sandbox_manager_unconfigured",
            extra={"event": "agent_profiling_sandbox_manager_unconfigured"},
        )
    try:
        policy_sync = ProfilingPolicySync(
            base_url=config.base_url,
            credential=identity.credential,
            host=identity.host,
            sandbox_manager=sandbox_manager_client,
        )
    except Exception:
        # Monitoring must not be a prerequisite for serving turns.
        logger.warning("agent_profiling_policy_unavailable", exc_info=True)
        if sandbox_manager_client is not None:
            sandbox_manager_client.close()
        return None
    services.callback(policy_sync.stop)
    return policy_sync


def _runtime_downloads(
    backend: SandboxBackend,
    runtime_settings: RuntimeSettings,
    services: contextlib.ExitStack,
    *,
    wake: Callable[[], None],
) -> RuntimeDownloads | None:
    """The worker that downloads agent versions, or ``None`` without a container backend."""
    if not isinstance(backend, ContainerBackend):
        return None
    offered = backend.downloaded_versions

    def downloaded() -> None:
        # Offered, or withdrawn, on the next beat, and not from a stale menu.
        offered.invalidate()
        wake()

    downloads = RuntimeDownloads(
        docker=backend.docker_binary,
        image=backend.image,
        namespace=backend.sandbox_namespace,
        image_menu=backend.image_menu,
        network=os.environ.get(ENV_RUNTIME_DOWNLOAD_NETWORK, "").strip()
        or DEFAULT_DOWNLOAD_NETWORK,
        registry=os.environ.get(ENV_RUNTIME_REGISTRY_URL, "").strip() or None,
        container_runtime=backend.runtime or None,
        # As a download starts: package code gets what the next sandbox would.
        sandbox_settings=runtime_settings.turn_settings,
        on_change=downloaded,
    )
    services.callback(downloads.stop)
    # A menu too long to report keeps these first (``version_stamp``).
    offered.targets = downloads.targets
    return downloads


def _measure_room(status: _HostStatus, identity: HostIdentity, settings: RuntimeSettings) -> bool:
    """Record whether a new sandbox has room here, and return whether that changed.

    Asked before the claim: a new chat that is claimed and then declined comes back first
    in the queue, and its launch failures would pause the claims of this host's own chats.
    """
    storage_before, memory_before = bool(status.storage_error), status.memory_short is not None
    status.memory_short = no_new_sandbox(status.memory, status.memory_short)
    status.reading_storage_since = time.monotonic()
    error = ""
    try:
        error = low_storage_error(settings.turn_settings()) or ""
    finally:
        # Before the reading counts as ended: a beat in between would report no reason at all.
        status.storage_error = error
        status.storage_read = True
        status.reading_storage_since = None
    for kind, before, now in (
        ("storage", storage_before, bool(status.storage_error)),
        ("memory", memory_before, status.memory_short is not None),
    ):
        if now != before:
            event = f"agent_host_{kind}_{'low' if now else 'recovered'}"
            detail = status.new_sandbox_error
            logger.warning(event, extra={"event": event, "host": identity.host, "detail": detail})
    return bool(status.new_sandbox_error) != (storage_before or memory_before)


def _host_heartbeat(
    config: _HostConfig,
    identity: HostIdentity,
    status: _HostStatus,
    turns: TurnPool,
    *,
    runtime_settings: RuntimeSettings,
    archive_settings: SandboxArchiveRuntimeSettings,
    capacity: HostCapacityCollector | None,
    downloads: RuntimeDownloads | None,
    retained_stop_worker: RetainedSandboxStopWorker,
    beat_sandbox_manager: _HostBeatSandboxManager,
    loops: HostLoops,
) -> HostHeartbeat:
    """The heartbeat: what each beat reports, and what its answer changes here."""
    backend = config.backend

    def report() -> BeatReport:
        settings_applied, settings_local = runtime_settings.report()
        # The claim loop reads the image. A beat never waits for Docker to inspect it.
        stamp, current = status.stamp, backend.version_stamp(inspect=False)
        return {
            "slots_total": status.limit,
            "launch_error": _launch_error(status, turns),
            # The claim loop's last reading: a file system that hangs must not stop the beats.
            "new_sandbox_error": status.new_sandbox_error,
            "sandbox_manager_url": _sandbox_manager_url_from_env(),
            "capabilities": _environment_host_capabilities(backend, status.stamp),
            "sandbox_runtime": stamp.get("sandbox_runtime"),
            # A failed read of the image says nothing about it: what is stored stays.
            "sandbox_image_digest": stamp.get("sandbox_image_digest") or None,
            "runtime_versions": stamp.get("runtime_versions") or None,
            "runtime_versions_available": None
            if current.get("sandbox_image_digest") == ""
            else current.get("runtime_versions_available"),
            "retained_sandboxes": _retained_sandbox_heartbeat_rows(beat_sandbox_manager),
            "capacity": None if capacity is None else capacity.latest(),
            "settings_applied": settings_applied,
            "settings_local": settings_local,
            "sandbox_archive_settings_applied_revision": archive_settings.report(),
            "runtime_downloads": None if downloads is None else downloads.report(),
            "config_reports": None if downloads is None else downloads.registry_report(),
            # After the sandboxes, whose reading brings the sandbox manager's.
            "host_loops": {**loops.report(RUNNER_LOOPS), **beat_sandbox_manager.loops},
        }

    def apply_archive_settings(settings: dict[str, Any]) -> None:
        # A gained or lost confirmation is reported at once.
        before = archive_settings.report()
        try:
            archive_settings.apply(settings)
        finally:
            if archive_settings.report() != before:
                pool.wake()

    pool = HostHeartbeat(
        base_url=config.base_url,
        identity=identity,
        report=report,
        on_runtime_downloads=None if downloads is None else downloads.apply,
        on_runtime_registry=None if downloads is None else downloads.set_registry,
        readiness_marker=_shared_live_ready_file(),
        on_settings=lambda admin: pool.wake() if runtime_settings.apply(admin) else None,
        on_sandbox_archive_settings=apply_archive_settings,
        on_residencies_lost=lambda lost: _handle_host_residencies_lost(lost, beat_sandbox_manager),
        on_retained_sandboxes_stop=retained_stop_worker.submit,
    )
    return pool


def _start_services(
    config: _HostConfig,
    identity: HostIdentity,
    status: _HostStatus,
    turns: TurnPool,
    qualification: HostQualification | None,
    environment_tests: EnvironmentTestWorker | None,
    services: contextlib.ExitStack,
) -> _ClaimLoop:
    """Start what runs beside the turns, and return the claim loop, ready to run.

    Each service registers its stop on ``services`` as it starts.
    """
    runtime_settings, archive_settings = _admin_settings(config, services)

    capacity = _start_host_capacity_collector(config.backend)
    if capacity is not None:
        services.callback(capacity.stop)
    policy_sync = _install_profiling_policy(config, identity, services)

    retained_stop_worker = RetainedSandboxStopWorker(_stop_retained_sandboxes)
    services.callback(retained_stop_worker.close)

    downloads = _runtime_downloads(
        config.backend,
        runtime_settings,
        services,
        # ``pool`` is built below, before the downloads start.
        wake=lambda: pool.wake(),
    )

    beat_sandbox_manager = _HostBeatSandboxManager()
    services.callback(beat_sandbox_manager.close)
    loops = HostLoops()
    pool = _host_heartbeat(
        config,
        identity,
        status,
        turns,
        runtime_settings=runtime_settings,
        archive_settings=archive_settings,
        capacity=capacity,
        downloads=downloads,
        retained_stop_worker=retained_stop_worker,
        beat_sandbox_manager=beat_sandbox_manager,
        loops=loops,
    )
    services.callback(pool.stop)
    if environment_tests is not None:
        # Registered last, so it stops first.
        services.callback(environment_tests.close)
    if policy_sync is not None:
        # Its own loop as well: a Stop must not wait out the heartbeat interval.
        policy_sync.start()
    if downloads is not None:
        downloads.start()
    # The first beat replaces what the control plane last read of this host. On a thread, since
    # a file system that hangs must not keep the host from saying so.
    first_reading = threading.Thread(
        target=_measure_room,
        args=(status, identity, runtime_settings),
        daemon=True,
        name="agent-first-storage-reading",
    )
    first_reading.start()
    first_reading.join(FIRST_STORAGE_ANSWER_S)
    pool.start()
    _drain_on_sigterm()

    logger.info(
        "serving this host until the control plane says otherwise",
        extra={
            "event": "agent_runner_serving",
            "worker_id": config.worker_id,
            "host": identity.host,
            "sandbox_backend": config.backend.name,
            "turns_at_once": status.limit,
        },
    )

    # One keep-alive client; credentials go per request, so a rotated one is used
    # at once and a release sends its own turn's token.
    return _ClaimLoop(
        config=config,
        identity=identity,
        status=status,
        turns=turns,
        qualification=qualification,
        pool=pool,
        environment_tests=environment_tests,
        sandbox_manager=beat_sandbox_manager,
        runtime_settings=runtime_settings,
        archive_settings=archive_settings,
        client=keepalive_client(),
        loops=loops,
    )


@dataclass
class _ClaimLoop:
    """Claims turns while this host is under its limit, and hands each to a child."""

    config: _HostConfig
    identity: HostIdentity
    status: _HostStatus
    turns: TurnPool
    qualification: HostQualification | None
    pool: HostHeartbeat
    environment_tests: EnvironmentTestWorker | None
    sandbox_manager: _HostBeatSandboxManager
    runtime_settings: RuntimeSettings
    archive_settings: SandboxArchiveRuntimeSettings
    client: httpx.Client
    loops: HostLoops
    work: _WorkWaiter = field(init=False)
    refusals: ClaimRefusals = field(init=False)
    #: Whether the loop ended because the control plane rejected this host.
    rejected: bool = False
    claims: int = 0

    def run(self) -> None:
        """Claim until this host is told to stop or its credential is rejected."""
        self.work = _WorkWaiter(
            base_url=self.config.base_url, interval_s=self.config.tick_s, client=self.client
        )
        self.refusals = ClaimRefusals(self.config.tick_s)
        while True:
            self._report_finished_turns()
            if self._must_stop():
                break
            self._follow_requested_limit()
            # Also while this host claims nothing, so that the state it reports ends with
            # the shortage.
            if _measure_room(self.status, self.identity, self.runtime_settings):
                self.pool.wake()
            if self._waited_before_claiming():
                continue
            self._claim_and_hand_over()

    def _report_finished_turns(self) -> None:
        for finished in self.turns.reap():
            with bind(
                job_id=finished.job_id,
                attempt_id=finished.attempt_id,
                thread_id=finished.thread_id,
            ):
                logger.info(
                    "agent_turn_finished",
                    extra={
                        "event": "agent_turn_finished",
                        "job_id": finished.job_id,
                        "attempt_id": finished.attempt_id,
                        "exit_code": finished.exit_code,
                    },
                )

    def _passed(self, held_back: str = "") -> None:
        """Count one pass of this loop. ``held_back`` says why this host could not take a turn.

        Its turns end in processes of their own, and an error of the loop itself ends the service.
        A draining host takes no turn on purpose, and measures nothing that would end an old error.
        """
        draining = self.identity.status == DRAINING_STATUS
        if not held_back and not draining and _launch_error(self.status, self.turns):
            held_back = "launch_error"
        with self.loops.run("claims") as this_pass:
            if held_back:
                this_pass.failed(held_back)

    def _must_stop(self) -> bool:
        if _STOPPING.is_set():
            self.loops.stopping()
            logger.info(
                "stopping; turns already running finish first",
                extra={"event": "agent_runner_stopping", "running": self.turns.running()},
            )
            return True
        if self.pool.removed.is_set():
            logger.warning(
                "this host's credential was rejected; not claiming further work",
                extra={"event": "agent_claims_ended", "host": self.identity.host},
            )
            self.rejected = True
            return True
        return False

    def _follow_requested_limit(self) -> None:
        # Clearing the number is an instruction too. A failed beat keeps the last one.
        confirmed = requested_slots(self.identity.slots_desired)
        target = self.config.host_default if confirmed is None else confirmed
        if target != self.status.limit:
            logger.info(
                "agent_host_concurrency_changed",
                extra={
                    "event": "agent_host_concurrency_changed",
                    "host": self.identity.host,
                    "was": self.status.limit,
                    "now": target,
                    "source": "host_default" if confirmed is None else "control_plane",
                    "running": self.turns.running(),
                },
            )
            self.status.limit = target
            # The scheduler admits against the number on the host row.
            self.pool.wake()

    def _waited_before_claiming(self) -> bool:
        """Whether something held this pass back; if so, the wait for it is over."""
        tick_s, limit = self.config.tick_s, self.status.limit
        if not self.pool.claimable:
            # In any other state the control plane has yet to take this host in, or takes none.
            if self.identity.status == DRAINING_STATUS:
                self._passed()
            time.sleep(tick_s)
            return True
        test_slots = int(self.environment_tests is not None and self.environment_tests.busy)
        if not self.turns.may_claim(max(0, limit - test_slots)):
            # Full, or in the pause after failed launches, during which a launch_error stands.
            self._passed()
            # A freed slot ends this wait at once; the tick is the fallback.
            self.turns.wait_for_slot(min(tick_s, 1.0) if self.turns.running() >= limit else tick_s)
            return True
        if not self._refresh_qualification():
            self._passed("runtime_unqualified")
        # After refreshing the attestation: a cached invalid image must not
        # prevent qualification of a repair.
        elif not _shared_live_deployment_ready(self.config.backend, self.status.stamp):
            self._passed("deployment_not_ready")
        # Before the archive settings, which a sandbox manager that is away cannot confirm.
        elif not self._sandbox_manager_ready():
            self._passed("sandbox_manager_away")
        elif not self.archive_settings.ready:
            # A stop-safety boundary: the sandbox manager must have confirmed the
            # complete revision, an explicit disabled policy included. It comes with a
            # heartbeat answer, after that answer's settings. Each answer withdraws it
            # for a moment, so this is no failed pass; the heartbeat logs a refusal.
            pass
        else:
            return False
        time.sleep(tick_s)
        return True

    def _refresh_qualification(self) -> bool:
        """Renew the proof of this host's runtime; ``False`` when it cannot be had now."""
        if self.qualification is None:
            return True
        try:
            self.qualification.refresh()
            stamp = self.qualification.backend.version_stamp()
        except SandboxError as exc:
            # Reported once per reason; refresh() backs off itself.
            error = f"runtime qualification failed: {exc}"
            if error != self.status.qualification_error:
                self.status.qualification_error = error
                logger.warning("agent_runtime_qualification_failed", exc_info=True)
                self.pool.wake()
            return False
        reported = (self.status.qualification_error, self.status.image_error())
        self.status.stamp, self.status.qualification_error = stamp, ""
        if reported != ("", self.status.image_error()):
            self.pool.wake()
        return True

    def _sandbox_manager_ready(self) -> bool:
        """Whether a turn claimed now would find its sandbox manager; reported when it changes."""
        try:
            with self.sandbox_manager.client() as client:
                ready = client.ready()
        except SandboxError:
            ready = True  # none is configured, which the turn says
        error = "" if ready else SANDBOX_MANAGER_AWAY
        if error != self.status.sandbox_manager_error:
            self.status.sandbox_manager_error = error
            if error:
                logger.warning(
                    "agent_sandbox_manager_away", extra={"event": "agent_sandbox_manager_away"}
                )
            # The answer to a beat also brings a restarted sandbox manager its archive policy.
            self.pool.wake()
        return ready

    def _claim_and_hand_over(self) -> None:
        # A distinct lease owner per turn, so logs can tell concurrent ones apart.
        self.claims += 1
        turn_worker_id = f"{self.config.worker_id}-{self.claims}"
        # Selected before the request: the wait for a claim is part of the startup.
        measurement = operation_profiling.start_operation(
            operation=STARTUP_OPERATION,
            host=self.config.host,
            worker_id=turn_worker_id,
        )
        # The claim is the first stage of a startup, which has no process of its own yet.
        log = StageLog()
        with log.stage(CLAIM):
            answer = self._claim(turn_worker_id, measurement)
        if answer is None:
            return
        attestation, payload = answer

        recovered = self.refusals.answered()
        if recovered is not None:
            logger.info("%s", recovered, extra={"event": "agent_claims_accepted_again"})
        if payload is None:
            self._passed()
            operation_profiling.discard(measurement)
            if self.environment_tests is not None:
                self.environment_tests.poll(
                    self.pool.credential,
                    attestation,
                    self.work.answer,
                    settings=self.runtime_settings.turn_settings(),
                )
            self.work.wait(self.pool.credential)
            return

        with bind(
            job_id=payload.get("job_id"),
            attempt_id=payload.get("attempt_id"),
            thread_id=payload.get("thread_id"),
        ):
            accepted = _hand_over_turn(
                payload,
                turns=self.turns,
                base_url=self.config.base_url,
                worker_id=turn_worker_id,
                measurement=_bound_measurement(measurement, payload),
                host_settings=self.runtime_settings.turn_settings(),
                client=self.client,
                claimed=log.told()[0],
            )
            self._passed("" if accepted else "turn_not_accepted")

    def _claim(
        self, turn_worker_id: str, measurement: operation_profiling.Measurement | None
    ) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        """The proof presented and the turn got, if any; ``None`` for a failed claim."""
        tick_s = self.config.tick_s
        try:
            with operation_profiling.span(measurement, "claim"):
                # The environment-test claim after an empty one presents it too.
                attestation = claim_attestation(
                    self.config.backend,
                    sandbox_archive_settings_applied_revision=self.archive_settings.report(),
                    host_settings=self.runtime_settings.turn_settings(),
                    storage_low=bool(self.status.new_sandbox_error),
                )
                payload = claim_payload(
                    base_url=self.config.base_url,
                    host_credential=self.pool.credential,
                    worker_id=turn_worker_id,
                    lease_ttl=self.runtime_settings.turn_settings()["lease_ttl_s"],
                    attestation=attestation,
                    client=self.client,
                )
        except ClaimUnreachable as exc:
            self._passed("control_plane_unreachable")
            operation_profiling.discard(measurement)
            logger.warning(
                "control plane unreachable, retrying: %s",
                exc,
                extra={"event": "agent_claim_unreachable", "worker_id": turn_worker_id},
            )
            time.sleep(tick_s)
            return None
        except httpx.HTTPStatusError as exc:
            self._passed("claim_refused")
            # Refused: wait longer each time, and say why only when that changes.
            operation_profiling.discard(measurement)
            delay, report = self.refusals.refused(exc.response)
            if report is not None:
                logger.warning(
                    "claim refused: %s; retrying with backoff",
                    report,
                    extra={
                        "event": "agent_claim_refused",
                        "worker_id": turn_worker_id,
                        "status_code": exc.response.status_code,
                    },
                )
            time.sleep(delay)
            return None
        except Exception as exc:
            self._passed("claim_failed")
            operation_profiling.discard(measurement)
            logger.warning(
                "claim failed unexpectedly: %s",
                exc,
                extra={
                    "event": "agent_claim_failed",
                    "worker_id": turn_worker_id,
                    "error_type": type(exc).__name__,
                },
            )
            time.sleep(tick_s)
            return None
        return attestation, payload


def run_forever(
    *,
    base_url: str,
    worker_id: str,
    backend: SandboxBackend | None = None,
    host: str | None = None,
    spawn_turn: Callable[[dict[str, Any]], LaunchResult] | None = None,
    tick_s: float = 5.0,
) -> int:
    """Serve this host: claim turns up to its limit, and run each in its own child.

    A changed limit never interrupts turns already running.
    """
    backend = backend or build_backend_from_env(keep_network_helper=True)
    qualification, stamp, host, host_default = _attest_host(
        backend, host=host, own_launcher=spawn_turn is not None
    )
    config = _HostConfig(
        base_url=base_url,
        worker_id=worker_id,
        backend=backend,
        host=host,
        host_default=host_default,
        tick_s=tick_s,
    )

    identity = ensure_enrolled(
        base_url=base_url,
        host=host,
        sandbox_manager_url=_sandbox_manager_url_from_env(),
        slots_total=host_default,
        capabilities=_environment_host_capabilities(backend, stamp),
    )

    status = _HostStatus(
        stamp=stamp,
        limit=host_default,
        memory=MemoryProbe(kata=getattr(backend, "runtime", None) == KATA_RUNTIME),
    )
    spare, turns = _turn_pool(config, qualification, spawn_turn)
    environment_tests = (
        EnvironmentTestWorker(base_url, backend, on_idle=turns.slot_freed)
        if isinstance(backend, ContainerBackend)
        else None
    )

    # The stops run in reverse of registration: environment tests, heartbeats,
    # then what fed them. ``services`` is closed whatever fails here.
    services = contextlib.ExitStack()
    try:
        loop = _start_services(
            config, identity, status, turns, qualification, environment_tests, services
        )
        immediate = False
        try:
            loop.run()
        except KeyboardInterrupt:
            immediate = True
        finally:
            try:
                spare.close(immediate=immediate)
                turns.shutdown(immediate=immediate)
            finally:
                try:
                    services.close()
                finally:
                    loop.client.close()
    finally:
        services.close()
    if loop.rejected:
        _stay_down()
    return 0


def _bound_measurement(
    measurement: operation_profiling.Measurement | None, payload: dict[str, Any]
) -> operation_profiling.Measurement | None:
    """Apply the target filter to a selection, now that the turn is known.

    One out of scope gives its slot back: it must not spend the experiment.
    """
    if measurement is None:
        return None
    try:
        job = ClaimedJob.from_response(payload)
    except (KeyError, TypeError, ValueError):
        # The child's problem to decline.
        operation_profiling.discard(measurement)
        return None
    if not operation_profiling.bind(
        measurement,
        attempt_id=job.attempt_id,
        job_id=job.job_id,
        thread_id=job.thread_id,
        sandbox_id=str((job.thread_sandbox or {}).get("sandbox_id") or "") or None,
        runtime_id=job.runtime,
        runtime_version=job.runtime_version,
        execution_profile=job.execution_profile,
    ):
        operation_profiling.discard(measurement)
        return None
    return measurement


def _hand_over_turn(
    payload: dict[str, Any],
    *,
    turns: TurnPool,
    base_url: str,
    worker_id: str,
    measurement: operation_profiling.Measurement | None,
    host_settings: Mapping[str, float],
    client: httpx.Client,
    claimed: Mapping[str, Any] | None = None,
) -> bool:
    """Give one claimed turn to a child, and requeue it only if it never began.

    Returns whether the child accepted it.

    A turn the child took is the child's: if it dies, the lease expires and the
    control plane decides under the retained-session rules.
    """
    job_id = str(payload.get("job_id") or "")
    try:
        delivery_job = ClaimedJob.from_response(payload)
    except (KeyError, TypeError, ValueError):
        delivery_job = None

    def deliver(outcome_stage: str) -> None:
        operation_profiling.finish(measurement, outcome="incomplete", failure_stage=outcome_stage)
        if delivery_job is not None:
            enqueue_delivery(
                measurement,
                job=delivery_job,
                base_url=base_url,
                drain_s=DELIVERY_HANDOFF_DRAIN_S,
            )

    # The child runs the part worth measuring; the parent holds the budget slot.
    context = operation_profiling.handoff_context(measurement)
    if measurement is not None and context is None:
        measurement.expired = measurement.expired or measurement.past_deadline()
        deliver(
            "expired_before_handoff"
            if measurement.expired
            else "selection_unavailable_before_handoff"
        )
        measurement = None
    payload = {
        **payload,
        "_worker_id": worker_id,
        **({"_profiling": context} if context else {}),
        # Fixed for the turn: a change on the admin page never lands mid-turn.
        **({"_host_settings": dict(host_settings)} if host_settings else {}),
        **({CLAIM_KEY: dict(claimed)} if claimed else {}),
    }
    try:
        result = turns.launch(payload)
    except Exception as exc:
        # This host cannot say the turn did not start, and an exception escaping
        # the loop would leave every running turn to its lease.
        logger.warning(
            "agent_turn_handover_failed",
            exc_info=True,
            extra={"event": "agent_turn_handover_failed", "job_id": job_id},
        )
        result = LaunchResult(LAUNCH_UNCERTAIN, None, f"{type(exc).__name__}: {exc}")
    if result.outcome == LAUNCH_STARTED:
        # The child owns the record now; the budget slot stays spent.
        if measurement is not None:
            measurement.finished = True
            measurement.reserved = False
        return True
    if result.outcome == LAUNCH_UNCERTAIN:
        deliver("handover_uncertain")
        logger.warning(
            "agent_turn_handover_uncertain",
            extra={
                "event": "agent_turn_handover_uncertain",
                "job_id": job_id,
                "detail": result.detail,
            },
        )
        return False
    deliver("not_started")
    worker_token = str(payload.get("worker_token") or "")
    released = bool(worker_token) and release_turn(
        base_url=base_url,
        worker_token=worker_token,
        job_id=job_id,
        reason="launch_failed",
        client=client,
    )
    logger.warning(
        "agent_turn_not_started",
        extra={
            "event": "agent_turn_not_started",
            "job_id": job_id,
            "detail": result.detail,
            "requeued": released,
        },
    )
    return False

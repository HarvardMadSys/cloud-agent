"""One attempt of a turn in its shared-live sandbox group.

A fixed sequence of stages: acquire the reserved group from the sandbox manager,
prepare the workspace, start or reuse the member's resident Agent CLI, admit and
stream the prompt, and settle both sides.
"""

from __future__ import annotations

import contextlib
import re
import threading
import time
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.claimed_job import (
    ClaimedJob,
    LeaseLost,
    model_connection_launch,
    require_residency_connection,
)
from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import CHAT_UPLOADS_DIR
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.run_beside import run_beside
from cloud_agent_host.container.sandbox import SandboxBackend, SandboxError
from cloud_agent_host.control_plane_client import ControlPlane, _log_control_failure
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.github_relay_env import residency_github_launch
from cloud_agent_host.launch.facets import launch_secrets
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.measurement_delivery import DELIVERY_HANDOFF_DRAIN_S
from cloud_agent_host.native_memories import give_native_memories
from cloud_agent_host.observe.resources import shared_member_resource_rollup
from cloud_agent_host.resident_probe import probe_live_resident
from cloud_agent_host.resident_transport import ResidentLaunch
from cloud_agent_host.runtimes import AgentRuntime, NormalizedEvent
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
    sandbox_manager_from_env,
)
from cloud_agent_host.service.attempt_lease import (
    Heartbeater,
    _retry_control_receipt,
    _retry_lifecycle_receipt,
    send_failure,
    send_finish,
)
from cloud_agent_host.service.local_settings import host_setting, source_import_max_bytes
from cloud_agent_host.service.measurement_sender import enqueue_delivery
from cloud_agent_host.session_lifecycle import CONFLICT_DISK_FULL
from cloud_agent_host.turn import prepared_workspace
from cloud_agent_host.turn.acquire_retry import (
    AcquireStopped,
    acquire_container_action,
    acquire_retrying_conflicts,
)
from cloud_agent_host.turn.group_reservation import (
    GroupPlan,
    GroupRefused,
    plan_group,
    reserve_group,
    shared_group_manifest,
)
from cloud_agent_host.turn.interrupted_turn import (
    can_go_on,
    leave_sandbox_manager,
    tell_control_plane,
)
from cloud_agent_host.turn.native_session import AnotherSession, verified_native_session_id
from cloud_agent_host.turn.restore_point import RestorePointRequest
from cloud_agent_host.turn.run_failure import (
    AGENT_NOT_STARTED,
    SANDBOX_DISK_FULL,
    SANDBOX_NOT_PREPARED,
    SANDBOX_PROCESSES_FULL,
    SANDBOX_SERVICE_SILENT,
    UNEXPECTED,
    control_plane_failure,
    from_sandbox,
    log_hidden_cause,
    out_of_disk_space,
    owner_text,
    with_reason,
)
from cloud_agent_host.turn.sandbox_room import SandboxRoom, sandbox_room
from cloud_agent_host.turn.sign_in_wait import open_resident_signed_in
from cloud_agent_host.turn.source_preparation import (
    GitSourcePrefetch,
    SourceRequest,
    WorktreeError,
    _choose_environment_snapshot,
    _resident_base_ready,
    _retained_head,
    import_retained_base,
    missing_repository_bases,
)
from cloud_agent_host.turn.startup_requests import (
    SANDBOX_OUT_OF_PROCESSES,
    SANDBOX_STOPPED,
    SNAPSHOT_LOAD_UNANSWERED,
    HandBack,
    ask_control_plane,
    fails_instead,
    release_to_queue,
    unanswered_goes_back,
    unserved,
)
from cloud_agent_host.turn.subscription_models import report_refused_start_models
from cloud_agent_host.turn.turn_stream import (
    _reportable_turn_resources,
    _stream_shared_agent_turn,
    _TurnOutcome,
)
from cloud_agent_host.upload_import import import_uploads as _import_uploads
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.contract.manager_members import SETTLE, SharedSettleRequest
from cloud_agent_shared.git.source_cancellation import SourcePreparationCancelled
from cloud_agent_shared.operation_profiling import SANDBOX_MANAGER_PRODUCER
from cloud_agent_shared.runtime_catalog import release_runtimes
from cloud_agent_shared.sandbox_restore import (
    CHECKPOINT_INVALID_RELEASE_REASON,
    RESTORE_FAILED_RELEASE_REASON,
)
from cloud_agent_shared.shared_protocol import DISK_FULL_RELEASE_REASON
from cloud_agent_shared.subscriptions import subscription_vendor

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_shared.environment import BoundEnvironment
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef

logger = get_logger("cloud_agent_host.runner")

#: How long the end of a turn may take to give the chat's login, a failed turn's, and one that its
#: owner stopped and waits for.
_LOGIN_S = 60.0
_FAILED_LOGIN_S = 5.0
_STOPPED_LOGIN_S = 2.0


def runtime_version_unavailable(job: ClaimedJob, backend: SandboxBackend) -> str | None:
    """Why this host cannot run the version the attempt is stamped with, if so.

    Normally unreachable: only a host rebuilt with a shorter menu that claims
    before its heartbeat says so. The image's own menu answers without Docker;
    a version not in it lists the downloaded ones anew, which takes seconds,
    since a menu read earlier could predate the download.
    """
    version = job.runtime_version
    if not version:
        release = release_runtimes().get(job.runtime)
        if release is not None:
            # No image carries it, so there is no default to fall back on.
            vendor = subscription_vendor(job.runtime)
            agent = vendor.agent if vendor is not None else job.runtime
            return (
                f"{agent} is not installed on this server. An admin installs it from "
                f"Settings → Agent versions, which downloads {release.publisher}'s release "
                "to every server."
            )
        return None
    available = (
        backend.version_stamp(downloads="skip").get("runtime_versions_available") or {}
    ).get(job.runtime)
    if available is not None and version in available:
        return None
    available = (
        backend.version_stamp(downloads="fresh").get("runtime_versions_available") or {}
    ).get(job.runtime)
    if available is None or version in available:
        return None
    return (
        f"this attempt is stamped {job.runtime} {version}, which this host does not "
        f"hold (it offers: {', '.join(available) or 'nothing'}). Update the agent to "
        "that version again from the admin Settings page so this host downloads it, "
        "or choose another version there."
    )


def _classify_startup_path(container_action: str, resident_action: str) -> str:
    """Name the startup path from the actions the supervisor actually took.

    ``unknown`` when they do not identify one: a guess would poison the comparison.
    """
    if container_action == "create":
        return "new_group"
    if container_action == "start":
        return "resume_stopped"
    if container_action == "reuse":
        if resident_action == "reuse":
            return "reuse_live"
        if resident_action in {"new", "resume"}:
            return "resume_running"
    return "unknown"


def _stage(measurement: operation_profiling.Measurement | None, name: str) -> str:
    """Record a stage boundary and return the name."""
    operation_profiling.mark(measurement, name)
    return name


def _run_shared_live_attempt(
    *,
    runtime: AgentRuntime,
    job: ClaimedJob,
    control: ControlPlane,
    heart: Heartbeater,
    backend: SandboxBackend,
    host: str | None,
    finish_attempt: Any,
    measurement: operation_profiling.Measurement | None = None,
    host_settings: Mapping[str, float] | None = None,
) -> int:
    """Deliver one chat turn to its supervisor-owned resident CLI member.

    A setting absent from ``host_settings`` is read from this process's environment.
    """
    settings = host_settings or {}
    operation_profiling.mark(measurement, "validate")
    try:
        plan = plan_group(job, backend=backend, host=host, settings=settings)
        reservation = reserve_group(
            plan, control=control, heart=heart, host=host, measurement=measurement
        )
        attempt = _SharedLiveAttempt(
            plan,
            reservation,
            runtime=runtime,
            control=control,
            heart=heart,
            finish_attempt=finish_attempt,
            measurement=measurement,
            settings=settings,
        )
    except GroupRefused as refused:
        send_failure(job.job_id, finish_attempt, str(refused), heart=heart)
        return 2
    except HandBack as unanswered:
        if fails_instead(job, unanswered) and not heart.cancel_requested:
            send_failure(job.job_id, finish_attempt, str(unanswered), heart=heart)
            return 2
        # The release takes back a reservation whose answer was lost, and ends a stopped
        # turn as cancelled.
        return 0 if release_to_queue(control, job, unanswered.reason, heart=heart) else 2
    except LeaseLost:
        return 3
    return attempt.run()


class _TurnOver(threading.Event):
    """Reads as set once ``over`` says so, for work that asks an event whether to go on."""

    def __init__(self, over: Callable[[], bool]) -> None:
        super().__init__()
        self._over = over

    def is_set(self) -> bool:
        return super().is_set() or self._over()


class _SharedLiveAttempt:
    """One reserved attempt, run as a sequence of stages (:meth:`run`).

    A stage returns the attempt's exit code when the attempt ends there, or
    ``None`` to go on. Whatever ends it, :meth:`run` releases or settles the
    group exactly once and reports the measurement.
    """

    # Set by the stages, each before any later stage or cleanup reads it.
    lease: dict[str, Any]
    acquire_started: float
    from_snapshot: bool
    # What the granted request did; what the whole stage did, any refused
    # request included, is ``startup_container_action``.
    container_action: str
    startup_container_action: str
    running: dict[str, Any]
    retained: RetainedChatBackend
    reused_workspace: bool
    launch: ResidentLaunch
    stage: str
    idle_timeout_s: float

    def __init__(
        self,
        plan: GroupPlan,
        reservation: dict[str, Any],
        *,
        runtime: AgentRuntime,
        control: ControlPlane,
        heart: Heartbeater,
        finish_attempt: Any,
        measurement: operation_profiling.Measurement | None,
        settings: Mapping[str, float],
    ) -> None:
        job = plan.job
        self.job = job
        self.runtime = runtime
        self.control = control
        self.heart = heart
        self.finish_attempt = finish_attempt
        self.measurement = measurement
        self.settings = settings
        self.mcp_url = plan.mcp_url
        self.manager = plan.manager
        self.reservation = reservation
        self.spec = ChatSandboxSpec.from_reservation(
            reservation, origin_thread_id=plan.origin_thread_id
        )
        self.activation_generation = int(reservation["activation_generation"])
        # A moved group is recreated from its checkpoint, never created empty.
        restore = reservation.get("restore") if reservation.get("state") == "restoring" else None
        if reservation.get("state") == "restoring" and not isinstance(restore, dict):
            raise GroupRefused("the control plane moved this chat without its checkpoint")
        self.restore = restore
        self.has_context = bool(reservation.get("last_settled_job_id"))
        self.native_session_id = str(reservation.get("native_session_id") or "").strip() or None
        #: The session this turn's agent has saved its prompt in; only a first turn asks for it.
        self.saved_session_id: str | None = None
        self.manifest = shared_group_manifest(reservation, thread_id=job.thread_id)
        self.supervisor: SandboxManagerClient | None = None
        self.source: GitSourcePrefetch | None = None
        self.lease = {}  # until the sandbox manager gives one
        self.lease_not_begun = False  # nor did it do anything toward one
        self.lease_token: str | None = None
        self.snapshot: EnvironmentSnapshotRef | None = None
        self.snapshot_outcome: str | None = None
        self.settled = False
        # The sandbox manager's session is good whatever the control plane's
        # receipt says next, and no longer leased to this attempt.
        self.locally_settled = False
        self.abandoned = False
        self.turn_admitted = False
        self.admission_asked = False  # the control plane may have admitted it
        self.terminals_suspended = False
        self.context_invalid = False
        self.failure_detail: str | None = None
        self.checkpoint_valid: bool | None = None  # what a failed restore found out about it
        self.unasked = False  # The acquire never reached the sandbox manager.
        self.base_sha: str | None = None  # until the workspace is prepared or resumed
        self.repository_bases: dict[str, str] = {}
        self.imported_base: str | None = None
        self.recovered_initial = False
        self.kept_prepared = False  # found the tree an unadmitted earlier turn prepared
        self.workspace_prepared = False  # prepared one here
        self.binary_found: bool | None = None  # until the container was asked
        self.sandbox_full = False  # it had no process left for this turn

    def run(self) -> int:
        """Run every stage; whatever ends the attempt leaves the group released or settled."""
        self.stage = _stage(self.measurement, "supervisor_acquire")
        self.context_status = "restored" if self.has_context else "new"
        self.idle_timeout_s = float(host_setting("chat_idle_timeout_s", self.settings))
        try:
            return self._run_stages()
        except LeaseLost:
            return 0 if self._refused_for_a_stop() else self._end_without_lease()
        except HandBack as exc:
            return self._hand_back(exc)
        except SourcePreparationCancelled:
            # The Stop, or the lost lease, ends the turn, and the clone with it.
            return self._hand_back(HandBack("source_stopped", SANDBOX_NOT_PREPARED))
        except Exception as exc:
            return self._end_failed(exc)
        finally:
            self._close()

    def _run_stages(self) -> int:
        steps: tuple[Callable[[], int | None], ...] = (
            self._acquire_group,
            self._mark_running,
            self._prepare_workspace,
            self._import_thread_uploads,
            self._record_initial_archive,
            self._preflight_runtime,
            self._prepare_agent,
            self._start_resident,
            self._admit_prompt,
        )
        for step in steps:
            exit_code = step()
            if exit_code is not None:
                return exit_code
        outcome = self._stream_turn()
        exit_code = self._end_unsettled_turn(outcome)
        if exit_code is not None:
            return exit_code
        return self._settle(outcome)

    def _acquired(self) -> tuple[SandboxManagerClient, str]:
        """The sandbox manager's client and this activation's lease, once acquired."""
        assert self.supervisor is not None and self.lease_token is not None
        return self.supervisor, self.lease_token

    def _lifecycle(self, phase: str, **fields: Any) -> None:
        event = NormalizedEvent("lifecycle", {"phase": phase, **fields})
        if self.turn_admitted:
            self.control.append_event(event)
            return
        with unanswered_goes_back(UNEXPECTED):
            self.control.append_event(event)

    def _ask[Answer](self, operation: str, call: Callable[[], Answer]) -> Answer:
        """Make a control-plane request before the prompt: repeated, or the turn goes back."""
        return ask_control_plane(operation, self.job, call, heart=self.heart, failure=UNEXPECTED)

    def _ask_after_events(self, operation: str, call: Callable[[], None]) -> None:
        """Make a request that writes an event of its own, after the events queued before it.

        They are delivered first, under their own retry: once the sender has given up on
        them, a repeat of ``call`` would go on without them.
        """
        with unanswered_goes_back(UNEXPECTED):
            self.control.flush()
        self._ask(operation, call)

    def _slot_id(self) -> int:
        return int(
            self.running.get("resident_slot_id") or self.reservation.get("resident_slot_id") or 0
        )

    def _cancelled(self) -> bool:
        return self.heart.cancel_requested or self.heart.lease_lost

    def _acquire_group(self) -> int | None:
        """Start preparing a new chat's source, then acquire the group from the sandbox manager."""
        job, spec = self.job, self.spec
        if not self.has_context:
            # Cannot touch the sandbox: its initial archive marker still has to
            # be probed, and may make this source unnecessary.
            self.source = GitSourcePrefetch(
                SourceRequest.for_job(job),
                uid=self.manager.backend.uid,
                gid=self.manager.backend.gid,
                max_bytes=source_import_max_bytes(self.settings),
            )
        self.snapshot, self.snapshot_outcome = _choose_environment_snapshot(
            job,
            spec,
            self.source,
            new_group=not self.has_context
            and self.restore is None
            and not self.reservation.get("container_id"),
            stopped=self._cancelled,
        )
        self.supervisor = supervisor = sandbox_manager_from_env()
        # One fragment per request. A refused one did work of its own, so the
        # record owes its fragment and says it is missing.
        acquire_calls: list[str | None] = []

        def acquire(conflict_wait_s: float | None) -> dict[str, Any]:
            acquire_call = operation_profiling.expect_fragment(
                self.measurement, SANDBOX_MANAGER_PRODUCER, "supervisor_acquire"
            )
            acquire_calls.append(acquire_call)
            # Before each request, so a proof made during it is never taken for younger than it is.
            self.acquire_started = time.monotonic()
            return supervisor.acquire_shared(
                spec,
                thread_id=job.thread_id,
                activation_generation=self.activation_generation,
                owner=f"attempt:{job.attempt_id}",
                has_settled_context=self.has_context,
                members=self.manifest,
                expected_container_id=self.reservation.get("container_id"),
                profiling=operation_profiling.measurement_context(self.measurement, acquire_call),
                start_seq=self.reservation.get("start_seq"),
                restore=self.restore,
                environment_snapshot=(
                    self.snapshot.model_dump(mode="json") if self.snapshot is not None else None
                ),
                conflict_wait_s=conflict_wait_s,
            )

        refusals: list[SandboxManagerError] = []
        try:
            lease = acquire_retrying_conflicts(
                acquire,
                job_id=job.job_id,
                stopped=self._cancelled,
                refusals=refusals,
            )
        except AcquireStopped as stopped:
            # The Stop, or the lost lease, ends the turn, not the conflict.
            if self._stopped_before_admission(None):
                return 0
            raise HandBack(
                "sandbox_busy", with_reason("sandbox busy", owner_text(stopped.refusal))
            ) from stopped
        except SandboxManagerError as exc:
            self.lease_not_begun = exc.not_begun and not refusals
            if self.restore is not None and (exc.status_code == 424 or exc.timed_out):
                self.checkpoint_valid = exc.checkpoint_valid
                raise HandBack(
                    CHECKPOINT_INVALID_RELEASE_REASON
                    if exc.checkpoint_valid is False
                    else RESTORE_FAILED_RELEASE_REASON,
                    with_reason("sandbox restore failed", owner_text(exc)),
                ) from exc
            self.unasked = exc.never_sent and not refusals
            if self.snapshot is not None and exc.timed_out:
                raise HandBack(SNAPSHOT_LOAD_UNANSWERED, SANDBOX_NOT_PREPARED) from exc
            if exc.status_code == 409:
                # A conflict that lasts, a stale lease, or one that outlasted the retries.
                full = exc.conflict == CONFLICT_DISK_FULL
                raise HandBack(
                    DISK_FULL_RELEASE_REASON if full else "sandbox_busy",
                    with_reason("sandbox busy", owner_text(exc)),
                ) from exc
            self.context_invalid = self._chat_is_gone(exc)
            raise
        self.lease = lease
        self.lease_token = str(lease["token"])
        if self.restore is not None:
            # The host made the container from it, whatever fails from here on.
            self.checkpoint_valid = True
        self._accept_lease(lease, acquire_calls[-1])
        self.startup_container_action = acquire_container_action(
            [refusal.container_action for refusal in refusals], self.container_action
        )
        return None

    def _accept_lease(self, lease: dict[str, Any], acquire_call: str | None) -> None:
        # Whether this attempt or an earlier one created it, the workspace must be kept.
        self.from_snapshot = bool(lease.get("environment_snapshot_id"))
        if self.snapshot is not None:
            self.snapshot_outcome = (
                "used"
                if lease.get("environment_snapshot_id") == self.snapshot.snapshot_id
                else str(lease.get("environment_snapshot_failure") or "unavailable")
            )
        self.container_action = str(lease.get("container_action") or "unknown")
        # Durations, not offsets, so they hang off the stage they happened in.
        operation_profiling.record_fragment(
            self.measurement,
            producer=SANDBOX_MANAGER_PRODUCER,
            call_id=acquire_call,
            stage="supervisor_acquire",
            response=lease,
        )
        if int(lease["activation_generation"]) != self.activation_generation:
            raise SandboxError("shared supervisor returned the wrong activation generation")
        if self.reservation.get("container_id") not in {None, lease.get("container_id")}:
            raise SandboxError("shared supervisor returned a replacement chat container")
        self.context_status = str(lease.get("context_status") or self.context_status)
        if self.context_status not in {"new", "live", "restored"}:
            raise SandboxError(
                f"shared supervisor returned invalid context {self.context_status!r}"
            )

    def _mark_running(self) -> int | None:
        """Record the running group, announce the turn, and hold the workspace's terminals."""
        job, lease = self.job, self.lease
        self.stage = _stage(self.measurement, "sandbox_running")
        self.running = self._ask(
            "sandbox_running_retry",
            lambda: self.control.mark_chat_sandbox_running(
                sandbox_generation=self.spec.generation,
                activation_generation=self.activation_generation,
                container_id=str(lease["container_id"]),
                context_status=self.context_status,
            ),
        )
        # Unless the sandbox manager proved the group bridge, every command checks for itself.
        self.retained = RetainedChatBackend(
            self.manager,
            self.spec,
            network_proved_at=(
                self.acquire_started if lease.get("network_verified") is True else None
            ),
        )
        self._lifecycle(
            "started",
            runtime=job.runtime,
            attempt_no=job.attempt_no,
            context_status=self.context_status,
            resident_state=lease.get("resident_state"),
            workspace_shared=True,
            container_id=lease["container_id"],
            activation_generation=self.activation_generation,
            **{**self.retained.sandbox_metadata(), **job.started_context_fields()},
        )
        if self._stopped_before_admission(None):
            return 0
        self.stage = _stage(self.measurement, "terminal_suspend")
        self.terminals_suspended = True  # also when the answer that says so is lost
        self._ask_after_events(
            "terminal_suspend_retry",
            lambda: self.control.suspend_terminals("workspace_preparing"),
        )
        return None

    def _prepare_workspace(self) -> None:
        """Check out a new chat's source, or bring a follow-up's workspace to its base."""
        if self.has_context:
            self._resume_workspace()
        else:
            self._prepare_first_workspace()
        if not self.repository_bases:
            self.repository_bases = missing_repository_bases(self.job.repositories, self.retained)

    def _prepare_first_workspace(self) -> None:
        # A container this acquire created holds no marker it wrote.
        if self.startup_container_action != "create":
            self._resolve_initial_archive()
        if not self.recovered_initial:
            self._prepare_new_workspace()

    def _resolve_initial_archive(self) -> None:
        # A previous activation may have committed the initial archive and died
        # before returning its receipt. Resolve that marker before anything
        # alters the prepared bytes it names.
        supervisor, token = self._acquired()
        self.stage = _stage(self.measurement, "initial_archive_status")
        initial_status = supervisor.initial_archive_status(
            self.spec,
            thread_id=self.job.thread_id,
            token=token,
            members=self.manifest,
            expected_container_id=str(self.lease["container_id"]),
            preparation_id=self.job.job_id,
        )
        enabled, prepared, stored = (
            initial_status.get(key) for key in ("enabled", "prepared", "stored")
        )
        recovered_base = initial_status.get("base_sha")
        if (
            enabled is prepared is stored is True
            and isinstance(recovered_base, str)
            and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", recovered_base)
        ):
            self.base_sha = recovered_base
            self.recovered_initial = True
            self.reused_workspace = True
            if self.source is not None:
                self.source.discard()
                self.source = None
        elif not (isinstance(enabled, bool) and prepared is False and stored is False):
            raise SandboxError("sandbox manager returned an invalid initial archive status")

    def _prepare_new_workspace(self) -> None:
        job, spec = self.job, self.spec
        self.stage = _stage(self.measurement, "workspace_reset")
        if prepared_workspace.take_for(self):
            return
        if (
            job.environment is not None
            and job.environment.setup_script
            and not self.from_snapshot
            and (self.startup_container_action != "create" or self.restore is not None)
        ):
            # What an earlier turn installed goes with the workspace. The record of it goes first:
            # a turn lost in between then repeats the script and never skips it.
            supervisor, token = self._acquired()
            supervisor.forget_installation(job.thread_id, token=token)
        self.manager.files.reset_unsettled_state(spec, keep_workspace=self.from_snapshot)
        self.stage = _stage(self.measurement, "checkout")
        if self.source is None:
            raise SandboxError("a new chat's source was never prepared")
        observer = operation_profiling.stage_observer(self.measurement)
        self.base_sha = self.source.import_into(
            self.manager.files, spec, observer=observer, stopped=self._cancelled
        )
        self.repository_bases = getattr(self.source, "repository_bases", {})
        if self.snapshot_outcome is not None:
            self.control.report_environment_snapshot(
                snapshot_id=(
                    None
                    if self.snapshot_outcome == "absent" or job.environment_snapshot is None
                    else job.environment_snapshot.snapshot_id
                ),
                outcome=self.snapshot_outcome,
                base_sha=self.base_sha,
            )
        self.reused_workspace = False
        self.stage = _stage(self.measurement, "workspace_permissions")
        if not self._needs_binary():
            self.manager.files.prepare_shared_workspace(spec)
            return
        # The preflight's question about PATH, which nothing from here to there changes: asked now,
        # its exec costs the turn no time of its own.
        self.binary_found, _ = run_beside(
            self._has_binary,
            lambda: self.manager.files.prepare_shared_workspace(spec),
            name="turn-binary-check",
        )

    def _needs_binary(self) -> bool:
        """Whether this turn may start a CLI that its container must hold on PATH.

        A release no image carries is on no PATH until its member starts, so its version check is
        the whole of its preflight.
        """
        return (
            self.lease.get("resident_state") != "live"
            and self.job.runtime not in release_runtimes()
        )

    def _has_binary(self) -> bool:
        return self.retained.has_binary(self.runtime.binary)

    def _resume_workspace(self) -> None:
        job = self.job
        self.stage = _stage(self.measurement, "native_workspace_resume")
        if not self.native_session_id:
            self.context_invalid = True
            raise SandboxError("shared chat has no native Agent CLI session locator")
        if not _resident_base_ready(CHAT_WORKDIR, job, self.retained):
            self.imported_base = import_retained_base(
                request=SourceRequest.for_job(job),
                files=self.manager.files,
                spec=self.spec,
                backend=self.retained,
                max_bytes=source_import_max_bytes(self.settings),
                stop=_TurnOver(self._cancelled),
            )
            if not _resident_base_ready(CHAT_WORKDIR, job, self.retained):
                self.context_invalid = True
                raise SandboxError("shared chat cannot resolve its pinned base commit")
            self._lifecycle(
                "base_imported", base_sha=self.imported_base, workspace_head_preserved=True
            )
        self.base_sha = job.base_sha or _retained_head(self.retained, job.repositories)
        self.reused_workspace = True

    def _import_thread_uploads(self) -> None:
        """Import the thread's uploads, before the turn is admitted.

        A follow-up re-populates a container that may have been rebuilt.
        """
        self.stage = "uploads"
        # Repeated whole: its receipt says what an interrupted import left to do.
        imported_uploads = self._ask(
            "uploads_retry",
            lambda: _import_uploads(
                job=self.job,
                control=self.control,
                files=self.manager.files,
                spec=self.spec,
                # A recovered baseline already holds the earlier thread uploads; a
                # replacement first turn can still add files of its own.
                fresh_container=not (
                    self.has_context or self.recovered_initial or self.kept_prepared
                ),
                container_id=str(self.lease["container_id"]),
            ),
        )
        if imported_uploads:
            self._lifecycle("uploads_imported", files=imported_uploads, path=CHAT_UPLOADS_DIR)

    def _record_initial_archive(self) -> None:
        """Capture a new chat's prepared workspace, then report the checkout."""
        if self.recovered_initial:
            self._lifecycle("initial_archive", enabled=True, stored=True, recovered=True)
        elif not self.has_context:
            self._capture_initial_archive()
        self._lifecycle(
            "checked_out",
            base_sha=self.base_sha,
            reused=self.reused_workspace,
            storage="docker_writable_layer",
            workspace_shared=True,
            # Nothing was cloned, so the owner is not told "repository ready".
            **({"temporary": True} if self.job.repo is None and not self.job.repositories else {}),
        )

    def _capture_initial_archive(self) -> None:
        # The workspace is complete, and no resident CLI or prompt exists yet.
        # The sandbox manager owns S3 access; the runner never holds cloud credentials.
        assert self.base_sha is not None  # the workspace is prepared
        supervisor, token = self._acquired()
        self.stage = _stage(self.measurement, "initial_archive")
        initial_archive = supervisor.capture_initial_archive(
            self.spec,
            thread_id=self.job.thread_id,
            token=token,
            members=self.manifest,
            expected_container_id=str(self.lease["container_id"]),
            preparation_id=self.job.job_id,
            base_sha=self.base_sha,
            # The bundle durable on the host fixes the bytes; S3 can follow.
        )
        archive_enabled = initial_archive.get("enabled")
        archive_stored = initial_archive.get("stored")
        upload = initial_archive.get("upload")
        # Not stored: its upload follows, or the workspace is too large to archive.
        unstored = archive_stored is False and upload in ("pending", "skipped")
        if not (
            (archive_enabled is False and archive_stored is False and not unstored)
            or (archive_enabled is True and (archive_stored is True or unstored))
        ):
            raise SandboxError("sandbox manager returned an invalid initial archive receipt")
        # A stored initial archive is what recovers this tree; else the marker does.
        self.workspace_prepared = archive_enabled is False or upload == "skipped"
        self._lifecycle(
            "initial_archive",
            enabled=archive_enabled,
            stored=archive_stored,
            **({"upload": upload} if unstored else {}),
        )

    def _preflight_runtime(self) -> int | None:
        """Refuse a runtime version or binary the group cannot run."""
        self.stage = _stage(self.measurement, "runtime_preflight")
        version_problem = runtime_version_unavailable(self.job, self.retained)
        if version_problem is not None:
            return self._fail(version_problem, lost=False)
        if self._needs_binary() and self.binary_found is None:
            self.binary_found = self._has_binary()
        if self.binary_found is False:
            return self._fail(
                f"runtime binary {self.runtime.binary!r} is not installed", lost=False, code=2
            )
        return None

    def _prepare_agent(self) -> int | None:
        """Prove the bridge, grant SSH access and prepare the environment, then free terminals."""
        job = self.job
        self.stage = _stage(self.measurement, "agent_network")
        # The environment's scripts and the CLI use the group's bridge: proved in place
        # before they start, unless the activation's own proof is recent enough.
        self.retained.require_network(observer=operation_profiling.stage_observer(self.measurement))
        if job.ssh_access is not None:
            # A newer state the control plane already pushed wins: what it
            # closed stays closed.
            supervisor, _token = self._acquired()
            supervisor.sync_ssh_access(
                job.thread_id,
                job.ssh_access.with_slot(job.thread_id, self._slot_id()),
                starting=True,
            )
        if job.environment is not None:
            exit_code = self._prepare_environment(job.environment)
            if exit_code is not None:
                return exit_code
        self.stage = _stage(self.measurement, "terminal_resume")
        self._ask_after_events("terminal_resume_retry", self.control.resume_terminals)
        self.terminals_suspended = False
        return None

    def _prepare_environment(self, environment: BoundEnvironment) -> int | None:
        supervisor, token = self._acquired()
        try:
            prepared = supervisor.prepare_environment(
                self.job.thread_id,
                environment,
                activation_owner=token,
                cancelled=self._cancelled,
            )
        except SandboxManagerError:
            # A Stop kills the running script, which is no failure of its own.
            if self._stopped_before_admission(self.base_sha):
                return 0
            raise
        self._lifecycle("environment_prepared", **prepared)
        return None

    def _start_resident(self) -> int | None:
        """Borrow the member's live CLI process, or open a residency and start one."""
        supervisor, token = self._acquired()
        launch = self._resident_launch()
        self.restore_point = RestorePointRequest(self)
        self.stage = _stage(self.measurement, "resident_start")
        resident_descriptor, resident_call = probe_live_resident(
            self.measurement,
            supervisor,
            lease=self.lease,
            thread_id=self.job.thread_id,
            token=token,
            launch=launch,
        )
        if resident_descriptor is None:
            opened = open_resident_signed_in(self, launch)
            if opened is None:
                return 0
            launch, resident_descriptor, resident_call = opened
        else:
            # What the process was started with and this turn was never sent. Taken out of the
            # answer, which the measurement reads next.
            self.control.add_secrets(resident_descriptor.pop("launch_secrets", {}))
        self.launch = launch
        self._record_resident(resident_descriptor, resident_call)
        return None

    def _give_kept_login(
        self, supervisor: SandboxManagerClient, token: str, *, within_s: float = _LOGIN_S
    ) -> None:
        """Give the control plane the chat's login when it changed in this chat.

        Copied out while this turn still holds the member. Any error but a lost
        lease leaves the login as it is for the next turn's end to give again;
        only the error's type is logged.

        A new sign-in is marked as sent before it is sent (``take_kept_login``) and keeps that
        mark until the control plane says that it has it, so one whose upload failed is given
        again as new. ``within_s`` bounds the whole of it, and a Stop's own limit is lower.
        """
        job = self.job
        if self.heart.cancel_requested:
            within_s = min(within_s, _STOPPED_LOGIN_S)
        deadline = time.monotonic() + within_s

        def left(most: float) -> float:
            return max(0.1, min(most, deadline - time.monotonic()))

        if job.kept_login is None or not job.kept_login.keeping:
            return
        try:
            copy = supervisor.capture_kept_login(job.thread_id, token=token, timeout_s=left(30.0))
            if not copy.get("changed"):
                return
            kept = self.control.keep_subscription_login(
                runtime=job.kept_login.runtime,
                content=str(copy["content"]),
                base_digest=copy.get("base"),
                signed_in_at=copy.get("signed_in_at"),
                timeout_s=left(10.0),
            )
            if kept:
                supervisor.mark_kept_login(
                    job.thread_id,
                    token=token,
                    digest=str(copy["digest"]),
                    over=str(copy["marker"]),
                    timeout_s=left(30.0),
                )
            logger.info(
                "chat sign-in given to the control plane",
                extra={"event": "kept_login_given", "job_id": job.job_id, "kept": kept},
            )
        except LeaseLost:
            raise
        except Exception as exc:
            logger.warning(
                "chat sign-in was not given to the control plane",
                extra={
                    "event": "kept_login_not_given",
                    "job_id": job.job_id,
                    "error_type": type(exc).__name__,
                },
            )

    def _resident_launch(self) -> ResidentLaunch:
        job = self.job
        return ResidentLaunch(
            thread_id=job.thread_id,
            runtime_id=job.runtime,
            runtime_version=job.runtime_version,
            native_session_id=self.native_session_id,
            model=job.model,
            reasoning_effort=job.reasoning_effort,
            credential=None,
            environment=job.environment,
            github_repo=job.repo or "",
            github_repositories=tuple((r.mount_path, r.repo) for r in job.repositories),
            plugins=tuple(job.plugins),
            mcp_server_ids=tuple(job.mcp_bindings),
            # The probe carries no credential: a live process holds its
            # residency's, which serves this turn too, and this turn's own token
            # dies with the attempt. Only ``_open_resident`` gives one.
            mcp_base_url=self.mcp_url if job.mcp_bindings else "",
            mcp_credential="",
            sandbox_mcp_servers=job.sandbox_mcp_servers if job.mcp_bindings else (),
            slot_id=self._slot_id(),
            residency_generation=int(self.running.get("residency_generation") or 0),
            # A process that runs on an older one is not lent.
            kept_login=job.kept_login,
            keeps_sign_in=job.kept_login is not None and job.kept_login.keeping,
            **model_connection_launch(job),
        )

    def _chat_is_gone(self, exc: SandboxManagerError) -> bool:
        """Whether a refusal says that the chat's container or native session no longer exists."""
        # A container this restore made and then lost holds nothing the checkpoint does not.
        return self.has_context and self.restore is None and exc.status_code == 410

    def _open_resident(
        self, launch: ResidentLaunch, *, signed_in_here: bool = False
    ) -> tuple[ResidentLaunch, dict[str, Any], str | None]:
        """Open a residency for a new CLI process and start it under that residency.

        ``signed_in_here``: the owner has signed in since the claim, in this chat. The kept
        sign-in the claim brought is older, and would replace or remove the new one.
        """
        job = self.job
        supervisor, token = self._acquired()
        # A repeat opens the next residency, which replaces one whose answer was lost.
        residency = self._ask(
            "sandbox_residency_retry",
            lambda: self.control.establish_shared_residency(sandbox_id=self.spec.sandbox_id),
        )
        credential = str(residency.get("credential") or "")
        # A turn on its owner's own vendor sign-in has none.
        subscription = job.model_connection is not None and job.model_connection.subscription
        if not credential and not subscription:
            raise SandboxError("control plane returned no shared residency credential")
        if credential and subscription:
            raise SandboxError("control plane returned a credential for a subscription turn")
        # The residency's, so this process serves later turns without a restart.
        mcp_credential = str(residency.get("mcp_credential") or "") if job.mcp_bindings else ""
        if job.mcp_bindings and not mcp_credential:
            raise SandboxError("control plane returned no shared residency MCP credential")
        grant_model = residency.get("model")
        if grant_model not in {None, job.model}:
            raise SandboxError("shared residency grant model does not match this turn")
        require_residency_connection(job, residency)
        launch = replace(
            launch,
            credential=credential,
            mcp_credential=mcp_credential,
            residency_generation=int(residency["generation"]),
            kept_login=None if signed_in_here else job.kept_login,
            **residency_github_launch(job.repo, residency, has_repositories=bool(job.repositories)),
        )
        # Masked from here on, before the process starts.
        self.control.add_secrets(launch_secrets(launch))
        resident_call = operation_profiling.expect_fragment(
            self.measurement, SANDBOX_MANAGER_PRODUCER, "resident_start"
        )
        try:
            resident_descriptor = supervisor.ensure_shared_resident(
                job.thread_id,
                token=token,
                launch=launch,
                profiling=operation_profiling.measurement_context(self.measurement, resident_call),
            )
        except SandboxManagerError as exc:
            report_refused_start_models(self.control, job, exc)
            self.context_invalid = self._chat_is_gone(exc)
            raise
        return launch, resident_descriptor, resident_call

    def _record_resident(
        self, resident_descriptor: dict[str, Any], resident_call: str | None
    ) -> None:
        self.context_status = str(resident_descriptor.get("context_status") or self.context_status)
        if self.context_status not in {"new", "live", "restored"}:
            raise SandboxError(
                f"shared supervisor returned invalid resident context {self.context_status!r}"
            )
        process_generation = int(resident_descriptor["process_generation"])
        resident_action = str(resident_descriptor.get("resident_action") or "unknown")
        operation_profiling.record_fragment(
            self.measurement,
            producer=SANDBOX_MANAGER_PRODUCER,
            call_id=resident_call,
            stage="resident_start",
            response=resident_descriptor,
        )
        if self.measurement is not None:
            operation_profiling.set_attributes(
                self.measurement,
                context_status=self.context_status,
                container_action=self.startup_container_action,
                resident_action=resident_action,
                startup_path=_classify_startup_path(self.startup_container_action, resident_action),
                process_generation=process_generation,
                container_id=str(self.lease["container_id"]),
                workspace_action=(
                    "keep_prepared"
                    if self.kept_prepared
                    else "prepare"
                    if not self.has_context
                    else ("base_import" if self.imported_base else "reuse")
                ),
            )
        continuity: tuple[str | None, str] = (None, "new")
        if self.context_status == "live":
            continuity = ("hot", "live")
        elif self.has_context:
            continuity = ("warm_native", "restored")
        self._ask(
            "sandbox_process_retry",
            lambda: self.control.record_chat_process(
                sandbox_generation=self.spec.generation,
                activation_generation=self.activation_generation,
                residency_generation=self.launch.residency_generation,
                process_generation=process_generation,
                continuity=continuity,
            ),
        )

    def _admit_prompt(self) -> int | None:
        """Admit the turn with the control plane: the last point at which a Stop costs nothing."""
        restore_point = self.restore_point.wait()
        self.stage = _stage(self.measurement, "prompt_admission")
        if self._stopped_before_admission(self.base_sha):
            return 0
        self.admission_asked = True
        with unanswered_goes_back(UNEXPECTED):
            # Not given up on for a Stop: an admission whose answer was lost would end with
            # the chat's context lost, and the turn ends at once when its stream begins.
            _retry_control_receipt(
                "prompt_admission_retry",
                self.job.job_id,
                lambda: self.control.admit_chat_turn(
                    sandbox_generation=self.spec.generation,
                    activation_generation=self.activation_generation,
                    residency_generation=self.launch.residency_generation,
                    restore_point=restore_point,
                ),
                heart=self.heart,
            )
        self.turn_admitted = True
        return None

    def _stream_turn(self) -> _TurnOutcome:
        """Hand the prompt over and relay the turn, then report the resources it used."""
        supervisor, token = self._acquired()
        job, control = self.job, self.control
        result_frame: dict[str, Any] | None = None
        try:
            self.stage = "turn_stream"
            # The last startup stage: a failure inside the turn is not one.
            operation_profiling.mark(self.measurement, "prompt_dispatch")

            def frozen(sample: operation_profiling.Measurement) -> None:
                enqueue_delivery(
                    sample, job=job, base_url=control._base, drain_s=DELIVERY_HANDOFF_DRAIN_S
                )

            outcome = _stream_shared_agent_turn(
                supervisor=supervisor,
                job=job,
                control=control,
                heart=self.heart,
                lease_token=token,
                timeout_s=host_setting("agent_timeout_s", self.settings),
                measurement=self.measurement,
                on_frozen=frozen,
                on_saved_session=self._keep_saved_session,
            )
            result_frame = outcome.result_frame
        finally:
            self._report_turn_resources(result_frame)
        return outcome

    def _keep_saved_session(self, session_id: str) -> None:
        self.saved_session_id = session_id.strip() or None

    def _report_turn_resources(self, result_frame: dict[str, Any] | None) -> None:
        # Posted before the terminal transition: both reports are fenced on this
        # attempt's live lease. Container totals include concurrent siblings, so a
        # stream that died before a terminal frame reports an explicit
        # zero-coverage row, and no turn summary at all.
        observed = result_frame.get("resources") if isinstance(result_frame, dict) else None
        if not isinstance(observed, dict):
            observed = None
        with contextlib.suppress(Exception):
            self.control.report_resources(
                shared_member_resource_rollup()
                if observed is None
                else {key: value for key, value in observed.items() if key != "turn_resources"}
            )
        with contextlib.suppress(Exception):
            reportable = _reportable_turn_resources((observed or {}).get("turn_resources"))
            if reportable is not None:
                self.control.report_turn_resources(reportable)

    def _end_unsettled_turn(self, outcome: _TurnOutcome) -> int | None:
        """End a turn the sandbox manager did not settle; ``None`` for one it did."""
        if outcome.settled_stop or outcome.settled_timeout:
            return None
        self.context_invalid = outcome.session_gone
        if outcome.exit_code == 130:
            self.failure_detail = "cancelled by owner after shared-session admission"
            self._abandon_before_finish(lost=True, detail=self.failure_detail)
            self._finish_decided("cancelled", "cancelled by owner", self.base_sha)
            return 0
        if outcome.exit_code == 124:
            return self._fail("shared Agent CLI turn exceeded its execution timeout", lost=True)
        if outcome.exit_code != 0 and not outcome.settled_failure:
            return self._fail(
                outcome.reported_failure
                or f"agent exited {outcome.exit_code}: {outcome.tail[-500:]}",
                lost=True,
            )
        if outcome.tool_errors:
            # Reported, not failed: tool errors alone do not prove this member
            # produced no useful state.
            self._lifecycle("shared_tool_errors_observed", count=len(outcome.tool_errors))
        return None

    def _settle(self, outcome: _TurnOutcome) -> int:
        """Settle the turn with the sandbox manager, then the control plane, then finish."""
        supervisor, token = self._acquired()
        job = self.job
        self.stage = _stage(self.measurement, "settlement")
        self._give_kept_login(supervisor, token)
        give_native_memories(job, supervisor, self.control, token)
        try:
            local_settle = _retry_lifecycle_receipt(
                "supervisor_settlement_retry",
                job.job_id,
                supervisor,
                SETTLE,
                job.thread_id,
                SharedSettleRequest.model_construct(
                    token=token, job_id=job.job_id, context_status=self.context_status
                ),
                heart=self.heart,
            )
            settled_session_id = verified_native_session_id(
                previous_session_id=self.native_session_id,
                observed_session_id=local_settle.get("native_session_id"),
                has_context=self.has_context,
            )
        except (AnotherSession, SandboxManagerError) as exc:
            # The agent answered from another session, so this chat's own is not to be trusted.
            self.context_invalid = isinstance(exc, AnotherSession) or exc.status_code == 410
            raise
        self.locally_settled = True
        _retry_control_receipt(
            "control_settlement_retry",
            job.job_id,
            lambda: self.control.settle_chat_sandbox(
                sandbox_generation=self.spec.generation,
                activation_generation=self.activation_generation,
                residency_generation=self.launch.residency_generation,
                context_status=self.context_status,
                native_session_id=settled_session_id,
                base_sha=self.base_sha,
                **({"repository_bases": self.repository_bases} if self.repository_bases else {}),
                idle_timeout_seconds=self.idle_timeout_s,
                prompt_lost=outcome.prompt_lost,
            ),
            heart=self.heart,
        )
        self.settled = True
        if outcome.settled_stop:
            self._finish_decided("cancelled", "cancelled by owner", self.base_sha)
            return 0
        if outcome.settled_timeout:
            limit = host_setting("agent_timeout_s", self.settings)
            self._finish_decided(
                "failed",
                f"shared Agent CLI turn exceeded its execution timeout of {limit:.0f} seconds; "
                "send a message to continue",
                self.base_sha,
            )
            return 1
        if outcome.settled_failure:
            # After the settlements, so later retries and historical forks keep
            # matching the CLI transcript.
            self._finish_decided(
                "failed",
                outcome.reported_failure
                or f"agent failed at native turn boundary: {outcome.tail[-500:]}",
                self.base_sha,
            )
            return 1
        try:
            self._lifecycle("shared_workspace_settled", workspace_shared=True)
        except LeaseLost:
            raise
        except Exception as exc:
            # Both settlements succeeded; a missing UI notice must not undo that.
            _log_control_failure("completion_event", job.job_id, exc)
        self._finish_decided("succeeded", "agent completed (shared workspace)", self.base_sha)
        return 0

    # ── ending the attempt ─────────────────────────────────────────────
    def _fail(self, detail: str, *, lost: bool, code: int = 1) -> int:
        self.failure_detail = detail
        self._abandon_before_finish(lost=lost, detail=detail)
        self._finish_decided("failed", self.failure_detail, self.base_sha)
        return code

    def _end_failed(self, exc: Exception) -> int:
        """End an attempt that failed; the turn goes back if nothing could serve it."""
        unadmitted = not (self.admission_asked or self.context_invalid)
        if unadmitted and (back := unserved(exc, self.job, self.supervisor)) is not None:
            return self._hand_back(back)
        room = SandboxRoom()
        if unadmitted and self.supervisor is not None and from_sandbox(exc):
            ran = self.lease.get("container_id") or self.reservation.get("container_id")
            room = sandbox_room(self.manager, self.spec, container_id=ran)
        if room.stopped:
            # The next attempt starts it again.
            stopped = HandBack(SANDBOX_STOPPED, self._owner_detail(exc, room))
            stopped.__cause__ = exc
            return self._hand_back(stopped)
        if room.processes:
            return self._fail_unfinished(exc, self._owner_detail(exc, room))
        self.sandbox_full = True
        full = HandBack(SANDBOX_OUT_OF_PROCESSES, SANDBOX_PROCESSES_FULL)
        full.__cause__ = exc
        return self._hand_back(full)

    def _make_room(self) -> None:
        """Stop the sandbox if it still has no process left once this chat's own have ended.

        What fills it then belongs to a terminal, a service or another chat, whose commands end
        too: nothing else can start beside them. It stays up while another chat's turn runs.
        """
        if self.supervisor is None or sandbox_room(self.manager, self.spec).processes:
            return
        try:
            self.supervisor.stop_full_sandbox(
                self.job.thread_id,
                generation=self.spec.generation,
                activation_generation=self.activation_generation,
            )
        except Exception as exc:
            _log_control_failure("full_sandbox_stop", self.job.job_id, exc)

    def _owner_detail(self, exc: Exception, room: SandboxRoom) -> str:
        """The reason recorded for a failure: its own text only if that is written for the owner."""
        written = owner_text(exc)
        if written is not None:
            return written
        if self.stage == "turn_stream" and isinstance(exc, SandboxManagerError) and exc.not_served:
            # The runner cannot tell a restart from a crash. Later, the answer is complete.
            return SANDBOX_SERVICE_SILENT
        if self.turn_admitted or not isinstance(
            exc, (DriverError, SandboxError, SandboxManagerError, WorktreeError)
        ):
            return with_reason(UNEXPECTED, control_plane_failure(exc))
        if out_of_disk_space(exc) and self.spec.disk_limit_mib and not room.disk:
            return SANDBOX_DISK_FULL
        return AGENT_NOT_STARTED if self.stage == "resident_start" else SANDBOX_NOT_PREPARED

    def _log_failure(self, exc: Exception) -> None:
        """Log which stage failed, and the cause the owner is not told."""
        _log_control_failure(self.stage, self.job.job_id, exc)
        cause = (exc.__cause__ or exc) if isinstance(exc, HandBack) else exc
        log_hidden_cause(
            cause, stage=self.stage, job_id=self.job.job_id, redactor=self.control.redactor
        )

    def _fail_unfinished(self, exc: Exception, detail: str) -> int:
        self.failure_detail = detail
        self._log_failure(exc)
        self._abandon_before_finish(lost=self.turn_admitted or self.context_invalid, detail=detail)
        self._report_failure()
        return 2

    def _end_without_lease(self) -> int:
        self.workspace_prepared = False  # no marker without the lease
        self.failure_detail = "attempt lease lost during shared live execution"
        operation_profiling.finish(self.measurement, outcome="lease_lost", failure_stage=self.stage)
        return 3

    def _hand_back(self, exc: HandBack) -> int:
        # The chat is unchanged. The activation is released, a group being
        # restored back to its checkpoint, and the turn back to the queue. When the
        # checkpoint itself is invalid, the control plane may mark the group lost instead.
        try:
            if self._stopped_before_admission(self.base_sha):
                return 0
        except LeaseLost:
            return self._end_without_lease()
        if fails_instead(self.job, exc):
            return self._fail_unfinished(exc, str(exc))
        self.failure_detail = str(exc)
        self._log_failure(exc)
        if self.terminals_suspended:
            # Released, this attempt may no longer do it, and the next one may be long in
            # coming.
            with contextlib.suppress(Exception):
                self.control.resume_terminals()
            self.terminals_suspended = False
        group = self._abandon_before_finish(
            lost=False,
            detail=self.failure_detail,
        )
        if group.get("state") == "lost":
            self._report_failure()
            return 2
        # Fenced by the lease alone, so it is sent even when the abandon got no answer.
        if release_to_queue(self.control, self.job, exc.reason, heart=self.heart):
            return 0
        if self.admission_asked:
            # Admitted after all, though its prompt was never sent.
            self._report_failure()
        return 2

    def _close(self) -> None:
        # A path that stopped before the prompt handoff still reports the stage
        # it stopped at; after a dispatch this is a no-op.
        operation_profiling.finish(
            self.measurement,
            outcome="failed" if self.failure_detail else "incomplete",
            failure_stage=self.stage,
        )
        if not self.settled and not self.abandoned:
            self._abandon_before_finish(
                lost=self.turn_admitted or self.context_invalid, detail=self.failure_detail
            )
        if self.source is not None:
            self.source.discard()
        if self.supervisor is not None:
            self.supervisor.close()
        if self.terminals_suspended:
            with contextlib.suppress(Exception):
                self.control.resume_terminals()

    def _abandon_before_finish(self, *, lost: bool, detail: str | None) -> dict[str, Any]:
        """Release the activation; the group as the control plane left it, ``{}`` if unknown."""
        if self.abandoned or self.settled:
            return {}
        unheard = self.admission_asked and not self.turn_admitted
        goes_on = (lost or unheard) and can_go_on(self)
        if self.workspace_prepared and not (lost or self.turn_admitted or self.heart.lease_lost):
            prepared_workspace.leave_from(self)  # still under the lease
        report = partial(tell_control_plane, self, lost=lost, goes_on=goes_on, detail=detail)
        # Only the control plane knows if an unheard turn was admitted. Without its answer the
        # sandbox manager is not told that the turn settled.
        group = report() if unheard else None
        ended = goes_on if group is None else group.get("last_settled_job_id") == self.job.job_id
        if (
            self.supervisor is not None
            and self.lease_token is not None
            and not self.locally_settled
        ):
            if self.turn_admitted and lost and not self.heart.lease_lost:
                # The CLI ran, and the chat runs no other turn: a login it refreshed is given now
                # or never. The sandbox manager refuses while the turn still runs there.
                with contextlib.suppress(LeaseLost):  # what follows meets it too
                    self._give_kept_login(
                        self.supervisor, self.lease_token, within_s=_FAILED_LOGIN_S
                    )
            leave_sandbox_manager(self, lost=lost and not goes_on, settled=ended)
        if self.sandbox_full:
            self._make_room()
        self.abandoned = True

        return report() if group is None else group

    def _report_failure(self) -> None:
        """End the turn as failed, or as cancelled once its owner asked it to stop."""
        # Telemetry never gates the authoritative transition. Masked before it
        # is cut, so the cut splits no value.
        detail = self.control.redactor.head(
            self.failure_detail or "shared live execution failed", 1000
        )
        if not self.heart.cancel_requested:
            try:
                self.control.append_event(NormalizedEvent("error", {"text": detail}))
                self.control.flush()  # the answer says whether a Stop was asked for
            except Exception as exc:
                _log_control_failure("error_event", self.job.job_id, exc)
        # A prompt that was sent had a workspace, whose base the chat's next message needs.
        base = {"base_sha": self.base_sha} if self.turn_admitted else {}
        finish = partial(self.finish_attempt, **base)
        send_failure(self.job.job_id, finish, detail, heart=self.heart)

    def _finish_decided(self, state: str, detail: str, base_sha: str | None) -> None:
        bases = {"repository_bases": self.repository_bases} if self.repository_bases else {}
        send_finish(
            self.job.job_id,
            lambda: self.finish_attempt(state, detail, base_sha=base_sha, **bases),
            heart=self.heart,
        )

    def _refused_for_a_stop(self) -> bool:
        """End the turn as cancelled if a Stop, not a lost lease, is why a call was refused.

        The control plane opens no residency for a stopped turn, and answers as for
        a lost lease. The turn still holds its lease then, and no prompt was
        admitted. A renewal tells the two apart: it is refused when the lease is
        gone, and otherwise says whether the owner asked to stop.
        """
        if self.turn_admitted or self.abandoned or self.heart.lease_lost:
            return False
        try:
            reply = _retry_control_receipt(
                "stop_check",
                self.job.job_id,
                lambda: self.control.heartbeat(self.heart.ttl),
                heart=self.heart,
            )
            if reply.get("cancel_requested") is not True:
                return False
            self.heart.cancel_requested = True
            return self._stopped_before_admission(self.base_sha)
        except (LeaseLost, httpx.HTTPError):
            return False

    def _stopped_before_admission(self, base_sha: str | None) -> bool:
        # Nothing has reached the CLI yet, so a Stop costs nothing: admitting
        # anyway would leave the native history a message never answered. Asked
        # again at each point where the turn may have waited.
        if self.heart.lease_lost:
            raise LeaseLost("lease lost before prompt admission")
        if not self.heart.cancel_requested:
            return False
        self.failure_detail = "cancelled by owner before prompt admission"
        operation_profiling.finish(self.measurement, outcome="cancelled", failure_stage=self.stage)
        self._abandon_before_finish(lost=False, detail=self.failure_detail)
        self._finish_decided("cancelled", "cancelled by owner", base_sha)
        return True

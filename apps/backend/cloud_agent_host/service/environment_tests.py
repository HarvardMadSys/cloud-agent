"""Execute isolated environment tests without an Agent CLI or model credential."""

from __future__ import annotations

import contextlib
import logging
import math
import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.environment_process import PHASE_UIDS
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.control_plane_client import worker_client
from cloud_agent_host.environment.environment_preparation import (
    RUNNING_PROGRESS_INTERVAL_S,
    EnvironmentPreparation,
    EnvironmentStepFailed,
    run_step,
    write_setup_marker,
)
from cloud_agent_host.environment.environment_run import as_created, environment_run_spec
from cloud_agent_host.local_settings import container_limits, source_import_max_bytes
from cloud_agent_host.owner_errors import (
    control_plane_failure,
    log_hidden_cause,
    log_hidden_text,
    owner_text,
)
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerError,
    sandbox_manager_from_env,
)
from cloud_agent_host.service.host_capabilities import claim_attestation
from cloud_agent_host.source_preparation import (
    SANDBOX_GIT_ENV,
    GitSourcePrefetch,
    SourceRequest,
)
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_host.service.host_control import WorkWait

logger = logging.getLogger(__name__)

#: One Sandbox Manager delete request takes as many snapshots.
_RETIRED_IMAGES_BATCH = 100
_HEARTBEAT_INTERVAL_S = 10.0
#: The least time between two tries to reach a control plane that does not answer.
_RETRY_S = 2.0
#: How long after its last accepted report a run may still be taken to hold its lease. The control
#: plane gives it 120 s; the rest is for a request that is still waiting for its answer.
_LEASE_HELD_S = 90.0

#: The least time between two claims without a wait's answer to go by, or after a claim
#: that took a run or failed.
POLL_INTERVAL_S = 5.0
#: The most time between two claims, and orphan sweeps, whatever was announced.
BACKSTOP_INTERVAL_S = 60.0
_SNAPSHOT_CLEANUP_INTERVAL_S = 600.0


#: What a run says that failed for a reason only this host's log tells.
_RUN_FAILED = "The server could not finish this run. Try again."
_RUN_CANCELLED = "Environment test cancelled"


class _RunFailed(RuntimeError):
    """A run failed or was cancelled; the message is written for the environment's owner."""


def _told(exc: Exception, *, cancelled: bool, run_id: str, redactor: SecretRedactor) -> str:
    """What the environment's owner reads of the error that ended a run; the rest is logged.

    An error may quote Docker, this host's files or an internal address
    (:mod:`cloud_agent_host.owner_errors`).
    """
    if isinstance(exc, (EnvironmentStepFailed, _RunFailed)):
        return str(exc)
    log_hidden_cause(exc, stage="environment", job_id=run_id, redactor=redactor)
    unnamed = _RUN_CANCELLED if cancelled else _RUN_FAILED
    return owner_text(exc) or control_plane_failure(exc) or unnamed


def claim_and_execute(
    *,
    client: httpx.Client,
    backend: Any,
    stop: threading.Event,
    cleanup_orphans: bool,
    cleanup_snapshots: bool,
    attestation: dict[str, Any] | None,
    settings: Mapping[str, float],
) -> bool:
    """Claim and execute one test or prebuild, after the cleanups that are due.

    ``attestation`` is the proof the claim loop just built; without one, this builds it.
    ``settings`` are what a turn claimed now would run with.
    """
    if cleanup_orphans:
        _remove_orphans(client, ChatSandboxManager(backend))
    if cleanup_snapshots:
        _delete_retired_snapshots(client)
    if stop.is_set():
        return False
    response = client.post(
        "/v1/agent/worker/environment-runs/claim",
        json={"attestation": claim_attestation(backend) if attestation is None else attestation},
    )
    response.raise_for_status()
    run = response.json()
    if not run:
        return False
    execute_test(client=client, run=run, backend=backend, stop=stop, settings=settings)
    return True


def _remove_orphans(client: httpx.Client, manager: ChatSandboxManager) -> None:
    response = client.get("/v1/agent/worker/environment-runs/orphans")
    response.raise_for_status()
    for orphan in response.json()["runs"]:
        spec = environment_run_spec(
            orphan["id"], int(orphan["lease_generation"]), orphan.get("image_digest")
        )
        inspection = manager.inspect(spec.container_name)
        if inspection is not None:
            manager.remove_environment_test(
                as_created(spec, inspection), container_id=inspection.container_id
            )
        client.post(
            f"/v1/agent/worker/environment-runs/{orphan['id']}",
            json={
                "generation": orphan["lease_generation"],
                "state": orphan["state"],
                "cleanup_complete": True,
            },
        ).raise_for_status()


class _RunReporter:
    """One environment run's reports to the control plane, and its heartbeat.

    ``cancelled`` ends this run only: the worker's stop is copied into it, never set from it.
    """

    def __init__(
        self,
        client: Any,
        run: dict[str, Any],
        *,
        redactor: SecretRedactor,
        image_digest: str | None,
        stop: threading.Event,
    ) -> None:
        self._client = client
        self._path = f"/v1/agent/worker/environment-runs/{run['id']}"
        self._generation = int(run["lease_generation"])
        self.redactor = redactor
        self._image_digest = image_digest
        self._stop = stop
        self.cancelled = threading.Event()
        if stop.is_set():
            self.cancelled.set()
        self._steps: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._report_lock = threading.Lock()
        self._began = time.monotonic()
        self._last_reported_at = self._began
        #: When the last accepted report was sent, from which its lease counts.
        self._renewed_at = self._began
        #: When a step or the heartbeat may report again after a report of theirs failed.
        self._retry_at = self._began
        self._running_progress_reported = False
        self._ended = threading.Event()
        self._beat = threading.Thread(target=self._heartbeat, name="environment-test-heartbeat")

    def start(self) -> None:
        """Start the heartbeat."""
        self._beat.start()

    def end(self) -> None:
        """Stop the heartbeat. Steps are still recorded, but no longer reported."""
        self._ended.set()
        self._beat.join(timeout=35)

    def report(
        self,
        state: str = "running",
        detail: str = "",
        *,
        cleanup_complete: bool = False,
        snapshot: dict[str, Any] | None = None,
        minimum_interval_s: float | None = None,
    ) -> bool:
        """Send one fenced update, coalescing only non-terminal running reports."""
        with self._report_lock:
            now = time.monotonic()
            if minimum_interval_s is not None and now - self._last_reported_at < minimum_interval_s:
                return False
            with self._lock:
                payload = {
                    "generation": self._generation,
                    "state": state,
                    "steps": [dict(s) for s in self._steps],
                    "detail": self.redactor.text(detail)[-1000:],
                    "image_digest": self._image_digest,
                    "cleanup_complete": cleanup_complete,
                    **({"snapshot": snapshot} if snapshot is not None else {}),
                }
            answer = self._client.post(self._path, json=payload)
            if answer.status_code == 409:
                self.cancelled.set()
            answer.raise_for_status()
            self._last_reported_at = time.monotonic()
            self._renewed_at = now
            return True

    def deliver(
        self,
        state: str = "running",
        detail: str = "",
        *,
        cleanup_complete: bool = False,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        """Send what no later report repeats, trying again for as long as a lease holds.

        A snapshot's receipt is given up with its run. The outcome of a cancelled run is still sent,
        and a closing worker tries that once.
        """
        given_up = self._stop if cleanup_complete else self.cancelled
        began = time.monotonic()
        while True:
            try:
                self.report(state, detail, cleanup_complete=cleanup_complete, snapshot=snapshot)
                return
            except httpx.HTTPError as exc:
                if (
                    not self._outlasts(exc)
                    or time.monotonic() - began >= _LEASE_HELD_S
                    or given_up.wait(_RETRY_S)
                ):
                    raise

    def _outlasts(self, exc: httpx.HTTPError) -> bool:
        """Whether the run still holds its lease after a report failed with ``exc``.

        A refusal ends it. A control plane that cannot be reached, or fails, has not said so: a
        deploy restarts it within a few seconds.
        """
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            if status < 500 and status not in {408, 429}:
                return False
        if time.monotonic() - self._renewed_at >= _LEASE_HELD_S:
            return False
        logger.warning(
            "environment run report failed; its lease still holds",
            extra={"event": "environment_run_report_failed", "error_type": type(exc).__name__},
        )
        return True

    def step(self, step: dict[str, Any]) -> None:
        """Record a step's latest state, and report it at most twice a second while it runs.

        One whose report fails is in the next report, as every step is in each.
        """
        with self._lock:
            prior = next(
                (i for i, s in enumerate(self._steps) if s["phase"] == step["phase"]), None
            )
            if prior is None:
                self._steps.append(dict(step))
            else:
                self._steps[prior] = dict(step)
        if self._ended.is_set():
            return
        if step["state"] == "running" and time.monotonic() < self._retry_at:
            return
        try:
            sent = self.report(
                minimum_interval_s=(
                    RUNNING_PROGRESS_INTERVAL_S
                    if step["state"] == "running" and self._running_progress_reported
                    else None
                )
            )
            if sent and step["state"] == "running":
                self._running_progress_reported = True
        except httpx.HTTPError as exc:
            if self._outlasts(exc):
                self._retry_at = time.monotonic() + _RETRY_S
                return
            # A refused report has cancelled the run: run_setup stops the script itself.
            if step["state"] != "running" or not self.cancelled.is_set():
                raise

    def _heartbeat(self) -> None:
        # A short tick, so a closing worker cancels its run at once.
        while not self._ended.wait(0.25):
            if self._stop.is_set() or time.monotonic() - self._began >= 1800:
                self.cancelled.set()
            if time.monotonic() < self._retry_at:
                continue
            try:
                # Every progress report renews the same lease.
                self.report(minimum_interval_s=_HEARTBEAT_INTERVAL_S)
            except httpx.HTTPError as exc:
                if not self._outlasts(exc):
                    self.cancelled.set()
                    return
                self._retry_at = time.monotonic() + _RETRY_S
            except ValueError:
                self.cancelled.set()
                return


def _verify(
    retained: RetainedChatBackend,
    bound: BoundEnvironment,
    script: str,
    reporter: _RunReporter,
    *,
    run_id: str,
) -> None:
    """Run the environment's verify script; a failure of it fails the run."""
    step: dict[str, Any] = {"phase": "verify", "state": "running", "output": ""}
    result = run_step(
        retained,
        bound,
        step,
        script=script,
        values="runtime",
        timeout_s=300,
        on_output=reporter.step,
        cancel=reporter.cancelled,
    )
    reporter.step(step)
    if not result.exit_code:
        return
    if result.script_output is None:
        # Its exec failed, and the script did not.
        log_hidden_text(
            result.detail,
            error_type="exec failed",
            stage="environment",
            job_id=run_id,
            redactor=reporter.redactor,
        )
    raise _RunFailed(f"Verification failed ({result.exit_code})")


def execute_test(
    *,
    client: httpx.Client,
    run: dict[str, Any],
    backend: Any,
    stop: threading.Event,
    settings: Mapping[str, float],
) -> None:
    """Prepare exact source, install/start/verify, then remove the ephemeral group."""
    bound = BoundEnvironment.model_validate(run["environment"])
    prebuild = run.get("purpose") == "prebuild"
    # Only a prebuild saves its installation, so it only installs: nothing a test's start
    # and verify scripts write with runtime values may reach another workspace.
    prepared = bound.model_copy(update={"start_script": ""}) if prebuild else bound
    target = run.get("snapshot") if prebuild else None
    manager = ChatSandboxManager(backend)
    memory_limit, cpu_limit, disk_limit_mib = container_limits(settings)
    spec = replace(
        environment_run_spec(
            run["id"],
            int(run["lease_generation"]),
            backend.version_stamp().get("sandbox_image_digest"),
        ),
        memory_limit=memory_limit,
        cpu_limit=cpu_limit,
        disk_limit_mib=disk_limit_mib,
    )
    reporter = _RunReporter(
        client,
        run,
        redactor=SecretRedactor(bound.secrets()),
        image_digest=spec.sandbox_image_digest,
        stop=stop,
    )
    cancelled = reporter.cancelled
    reporter.start()
    container_id = None
    source = None
    outcome = "failed"
    detail = "Environment test interrupted"
    try:
        if cancelled.is_set():
            raise _RunFailed(_RUN_CANCELLED)
        if prebuild and (target is None or not bound.setup_fingerprint):
            # Its snapshot was deleted after it was queued.
            raise _RunFailed("This prebuild has no installation snapshot to save")
        manager.create(spec)
        inspection = manager.start(spec)
        container_id = inspection.container_id
        request = SourceRequest(
            repo=run["repo"],
            base_sha=run["base_sha"],
            thread_id=spec.thread_id,
            clone_token=run.get("clone_token"),
        )
        source = GitSourcePrefetch(
            request,
            uid=backend.uid,
            gid=backend.gid,
            max_bytes=source_import_max_bytes(settings),
        )
        source_sha = source.import_into(manager.files, spec)
        manager.files.prepare_shared_workspace(spec)
        retained = RetainedChatBackend(manager, spec)
        EnvironmentPreparation().prepare(
            retained, prepared, callback=reporter.step, cancel=cancelled
        )
        if bound.verify_script and not prebuild:
            _verify(retained, bound, bound.verify_script, reporter, run_id=str(run["id"]))
        if cancelled.is_set():
            raise _RunFailed(_RUN_CANCELLED)
        if target is not None:
            reporter.deliver(
                snapshot=_save_snapshot(
                    manager,
                    spec,
                    bound,
                    run,
                    target,
                    container_id=container_id,
                    source_sha=source_sha,
                    lockfiles=source.lockfiles(),
                )
            )
        outcome, detail = "succeeded", ""
    except Exception as exc:
        outcome = "cancelled" if cancelled.is_set() else "failed"
        detail = _told(
            exc, cancelled=cancelled.is_set(), run_id=str(run["id"]), redactor=reporter.redactor
        )
    finally:
        reporter.end()
        if source is not None:
            source.discard()
        _remove_run(manager, spec, reporter, container_id, outcome, detail)


def _remove_run(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    reporter: _RunReporter,
    container_id: str | None,
    outcome: str,
    detail: str,
) -> None:
    """Remove the run's container, then report its outcome with cleanup complete.

    One that cannot be removed stays an orphan for the next poll.
    """
    inspection = manager.inspect(spec.container_name)
    if inspection is not None:
        container_id = inspection.container_id
        try:
            manager.remove_environment_test(spec, container_id=container_id)
        except Exception:
            with contextlib.suppress(httpx.HTTPError):
                reporter.report("running", "Environment cleanup is pending")
            return
    if container_id:
        EnvironmentPreparation().forget(container_id)
    with contextlib.suppress(httpx.HTTPError):
        reporter.deliver(outcome, detail, cleanup_complete=True)


def _save_snapshot(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    bound: BoundEnvironment,
    run: dict[str, Any],
    target: dict[str, Any],
    *,
    container_id: str,
    source_sha: str,
    lockfiles: dict[str, str] | None,
) -> dict[str, Any]:
    """Turn this run's container into an installation snapshot and return its receipt."""
    if lockfiles is None:
        raise _RunFailed("the checkout's dependency manifests are unknown")
    write_setup_marker(
        manager.markers,
        spec,
        container_id,
        setup_fingerprint=bound.setup_fingerprint,
        binding_id=bound.binding_id,
        snapshot_id=str(target["snapshot_id"]),
    )
    # The setup script could have swapped a tracked directory for a link or doctored the
    # index, so the removal runs as the installer too: it deletes only what that script
    # could have. As the sandbox user it could reach files every later workspace keeps.
    # And its Git runs no command the configuration names (SANDBOX_GIT_ENV).
    # A submodule is tracked as a directory. ``-d`` removes the empty one of a submodule
    # nothing initialised, and refuses one with content, which setup may have put there.
    removed = manager.exec_capture(
        spec,
        [
            "/bin/sh",
            "-c",
            "set -eu; git ls-files -z | LC_ALL=C xargs -0 -r rm -df --; rm -rf .git",
        ],
        env=dict(SANDBOX_GIT_ENV),
        workdir="/workspace",
        timeout_s=300,
        user_uid=PHASE_UIDS["setup"],
        user_gid=manager.backend.gid,
        expected_container_id=container_id,
    )
    if removed.returncode != 0:
        message = "the repository could not be removed from the snapshot"
        if b"Directory not empty" in removed.stderr:
            message += (
                ": a tracked path is a directory with content, such as a submodule the install "
                "script initialised, which a snapshot cannot keep"
            )
        raise _RunFailed(message)
    manager.stop(spec, expected_container_id=container_id)
    receipt = sandbox_manager_from_env().capture_environment_snapshot(
        run_id=str(run["id"]),
        lease_generation=int(run["lease_generation"]),
        container_id=container_id,
        sandbox_image_digest=spec.sandbox_image_digest,
        owner=str(target["owner"]),
        snapshot_id=str(target["snapshot_id"]),
    )
    return {**receipt, "lockfiles": lockfiles, "source_sha": source_sha}


def _delete_retired_snapshots(client: httpx.Client) -> None:
    """Delete retired snapshots' stored objects, and drop retired images held here."""
    try:
        supervisor = sandbox_manager_from_env()
    except SandboxError:
        # Without a Sandbox Manager this host neither stores nor holds snapshots.
        return
    response = client.get("/v1/agent/worker/environment-snapshots/deletions")
    response.raise_for_status()
    retired = response.json()["snapshots"]
    if retired:
        for snapshot_id in supervisor.delete_environment_snapshots(retired):
            confirmed = client.post(f"/v1/agent/worker/environment-snapshots/{snapshot_id}/deleted")
            if confirmed.status_code == 409:
                # Handed on after this host's lease ended; its new host closes it.
                logger.info(
                    "environment_snapshot_deletion_not_held",
                    extra={
                        "event": "environment_snapshot_deletion_not_held",
                        "snapshot_id": snapshot_id,
                    },
                )
    try:
        held = supervisor.environment_snapshot_images()
    except SandboxManagerError:
        return
    for start in range(0, len(held), _RETIRED_IMAGES_BATCH):
        answer = client.post(
            "/v1/agent/worker/environment-snapshots/retired",
            json={"snapshot_ids": held[start : start + _RETIRED_IMAGES_BATCH]},
        )
        answer.raise_for_status()
        drop = [
            {**item, "object_key": None, "version_id": None} for item in answer.json()["snapshots"]
        ]
        if drop:
            supervisor.delete_environment_snapshots(drop)


def _announced_since(announced: str, looked: str | None) -> bool:
    """Whether the announcement ``announced`` came after ``looked`` (``process:number``).

    One from another control-plane process counts as after.
    """
    if looked is None:
        return True
    process, _, number = announced.rpartition(":")
    looked_process, _, looked_number = looked.rpartition(":")
    if process != looked_process:
        return True
    return int(number) > int(looked_number)


class EnvironmentClaimClock:
    """When an idle host next asks the control plane for an environment run.

    After a claim that found nothing it asks when a wait's answer names a later announcement
    (``WorkWait.environment``), and otherwise once every :data:`BACKSTOP_INTERVAL_S`.
    Without an answer, or after a claim that took a run or failed, it asks every
    :data:`POLL_INTERVAL_S`.
    """

    def __init__(self) -> None:
        self._sent = -math.inf
        #: The last wait's answer when the claim in flight was sent.
        self._sending: WorkWait | None = None
        #: Whether the last claim, sent under a wait's answer, found nothing.
        self._settled = False
        #: The announcement that claim was sent under.
        self._looked: str | None = None

    def due(self, answer: WorkWait | None, *, now: float) -> bool:
        """Whether to claim at ``now`` (monotonic), given the claim loop's last wait answer."""
        since = now - self._sent
        if answer is None or not self._settled:
            return since >= POLL_INTERVAL_S
        if since >= BACKSTOP_INTERVAL_S:
            return True
        return answer.environment is not None and _announced_since(answer.environment, self._looked)

    def sending(self, answer: WorkWait | None, *, now: float) -> None:
        """A claim is going out at ``now``, under ``answer``."""
        self._sent = now
        self._sending = answer

    def answered(self, *, found: bool | None) -> None:
        """The claim found a run, found none, or (``None``) failed."""
        answer = self._sending
        self._settled = found is False and answer is not None
        self._looked = answer.environment if self._settled and answer is not None else None


class EnvironmentTestWorker:
    """Keep test execution and orphan RPCs off the host's coding-task claim loop."""

    def __init__(
        self, base_url: str, backend: Any, *, on_idle: Callable[[], None] | None = None
    ) -> None:
        self._base_url = base_url
        self._backend = backend
        #: Called once a poll is over, so a claim loop waiting at capacity wakes at once.
        self._on_idle = on_idle
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: Cleared before ``on_idle``: the loop it wakes must find the slot free while the
        #: thread is still exiting.
        self._in_flight = False
        self._claims = EnvironmentClaimClock()
        self._next_cleanup = 0.0
        self._next_snapshot_cleanup = 0.0
        self._client: httpx.Client | None = None
        self._credential = ""

    @property
    def busy(self) -> bool:
        """Count an in-flight claim or test as one reserved local slot."""
        return self._in_flight

    def poll(
        self,
        credential: str,
        attestation: dict[str, Any] | None = None,
        answer: WorkWait | None = None,
        *,
        settings: Mapping[str, float],
    ) -> None:
        """Start at most one bounded poll without waiting for its HTTP or script work.

        ``answer`` is the claim loop's last wait answer (:class:`EnvironmentClaimClock`).
        """
        if self._stop.is_set() or self.busy:
            return
        now = time.monotonic()
        cleanup = now >= self._next_cleanup
        snapshots = now >= self._next_snapshot_cleanup
        if not (cleanup or snapshots or self._claims.due(answer, now=now)):
            return
        if cleanup:
            self._next_cleanup = now + BACKSTOP_INTERVAL_S
        if snapshots:
            self._next_snapshot_cleanup = now + _SNAPSHOT_CLEANUP_INTERVAL_S
        self._claims.sending(answer, now=now)
        client = self._client_for(credential)

        def execute() -> None:
            found: bool | None = None
            try:
                found = claim_and_execute(
                    client=client,
                    backend=self._backend,
                    stop=self._stop,
                    cleanup_orphans=cleanup,
                    cleanup_snapshots=snapshots,
                    attestation=attestation,
                    settings=settings,
                )
            except Exception:
                logger.warning("environment_test_poll_failed")
            finally:
                self._claims.answered(found=found)
                self._in_flight = False
                if self._on_idle is not None:
                    self._on_idle()

        self._thread = threading.Thread(target=execute, name="environment-test", daemon=True)
        self._in_flight = True
        try:
            self._thread.start()
        except BaseException:
            self._in_flight = False
            raise

    def _client_for(self, credential: str) -> httpx.Client:
        """The client presenting ``credential``; called only between runs."""
        if self._client is None or credential != self._credential:
            if self._client is not None:
                self._client.close()
            self._client = worker_client(
                base_url=self._base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {credential}"},
                timeout=30,
            )
            self._credential = credential
        return self._client

    def close(self) -> None:
        """Cancel in-flight preparation and allow its fenced cleanup to finish."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=45)
        # A run still cleaning up keeps its client for its last report.
        if self._client is not None and not self.busy:
            self._client.close()

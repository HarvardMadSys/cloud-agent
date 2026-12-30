"""One claimed turn, in the child process the host service started for it."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

from cloud_agent_host.claimed_job import (
    ClaimedJob,
    LeaseLost,
    claim_secret_values as _claim_secret_values,
)
from cloud_agent_host.container.sandbox import (
    ContainerBackend,
    SandboxBackend,
    SandboxError,
    build_backend_from_env,
)
from cloud_agent_host.control_plane_client import ControlPlane, _log_control_failure
from cloud_agent_host.local_settings import host_setting, low_storage_error
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.measurement_delivery import DELIVERY_DRAIN_S
from cloud_agent_host.runtimes import get_runtime
from cloud_agent_host.sandbox_manager_client import sandbox_manager_from_env
from cloud_agent_host.service.attempt_lease import (
    HEARTBEAT_INTERVAL_S,
    Heartbeater,
    send_failure,
)
from cloud_agent_host.service.host_runtime import (
    HANDOVER_ACCEPTED,
    HANDOVER_DECLINED,
    decode_turn,
    write_handover,
)
from cloud_agent_host.service.measurement_sender import enqueue_delivery
from cloud_agent_host.service.runner_stop import drain_on_sigterm as _drain_on_sigterm
from cloud_agent_host.service.runtime_qualification import VERDICT_KEY, adopt_verdict
from cloud_agent_host.service.turn_launch import CLAIM_KEY, handed_worker_id, read_turn_input
from cloud_agent_host.turn.shared_live_attempt import _run_shared_live_attempt
from cloud_agent_host.turn.startup_requests import ask_next_try, release_to_queue, unserved
from cloud_agent_host.turn.startup_stages import StartupStages
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.host_settings import (
    HOST_SETTINGS_BY_KEY,
    RUNNER_SETTING_KEYS,
    reported_values,
)
from cloud_agent_shared.log_context import bind_process

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = get_logger("cloud_agent_host.runner")


def run_turn(
    job: ClaimedJob,
    *,
    base_url: str,
    worker_id: str,
    backend: SandboxBackend,
    host: str | None = None,
    measurement: operation_profiling.Measurement | None = None,
    host_settings: Mapping[str, float] | None = None,
    startup: StartupStages | None = None,
) -> int:
    """Deliver one already-claimed turn, report its outcome, then what it measured."""
    logger.info(
        "agent_attempt_claimed",
        extra={
            "event": "agent_attempt_claimed",
            "job_id": job.job_id,
            "attempt_id": job.attempt_id,
            "attempt_no": job.attempt_no,
            "runtime": job.runtime,
            "worker_id": worker_id,
            "host": host,
        },
    )
    control = ControlPlane(
        base_url, job.worker_token, secrets=_claim_secret_values(job), runtime=job.runtime
    )
    control.job_id = job.job_id
    startup = startup or StartupStages(measurement)
    startup.send_with(control)
    # As the parent claimed it, so renewals ask for the same length.
    lease_ttl = host_setting("lease_ttl_s", host_settings)
    heart = Heartbeater(control, ttl=lease_ttl, interval=HEARTBEAT_INTERVAL_S)
    try:
        heart.start()
        try:
            runtime = get_runtime(job.runtime)
        except KeyError as exc:
            operation_profiling.finish(
                measurement, outcome="failed", failure_stage="runtime_lookup"
            )
            startup.fail(stopped=heart.cancel_requested)
            send_failure(job.job_id, control.finish, str(exc), heart=heart)
            return 2
        return _run_shared_live_attempt(
            runtime=runtime,
            job=job,
            control=control,
            heart=heart,
            backend=backend,
            host=host,
            finish_attempt=control.finish,
            measurement=measurement,
            host_settings=host_settings,
            startup=startup,
        )
    except LeaseLost as exc:
        _log_control_failure("attempt_dispatch_fenced", job.job_id, exc)
        return 3
    except Exception as exc:
        # Preparation before the shared handler failed: report a terminal
        # outcome before renewal stops, or the attempt reads as a lost lease.
        _log_control_failure("attempt_dispatch", job.job_id, exc)
        startup.fail(stopped=heart.cancel_requested)
        try:
            if _returned_to_queue(exc, job, control, heart):
                return 0
        except LeaseLost as lost:
            _log_control_failure("attempt_dispatch_fenced", job.job_id, lost)
            return 3
        failure = f"attempt dispatch failed ({type(exc).__name__})"
        send_failure(job.job_id, control.finish, failure, heart=heart)
        return 2
    finally:
        # For an attempt refused before the shared handler started.
        operation_profiling.finish(measurement, outcome="incomplete", failure_stage="preflight")
        heart.stop()
        control.close()
        # A bounded sweep for a record the turn ended before queueing. A slow or
        # unreachable control plane must not hold this process open.
        enqueue_delivery(measurement, job=job, base_url=base_url, drain_s=DELIVERY_DRAIN_S)


def _returned_to_queue(
    exc: Exception, job: ClaimedJob, control: ControlPlane, heart: Heartbeater
) -> bool:
    """Hand a turn back that failed before its sandbox because the sandbox manager was away.

    Raises:
        LeaseLost: The turn is no longer this attempt's to end.
    """
    if control.admission_asked:
        return False
    try:
        with contextlib.closing(sandbox_manager_from_env()) as manager:
            back = unserved(exc, manager)
    except SandboxError:
        return False  # this host has none
    if back is None:
        return False
    next_try = ask_next_try(control, job, back.reason, heart=heart)
    return next_try.goes_back and release_to_queue(control, job, next_try, heart=heart)


def _turn_host_settings(raw: Any) -> dict[str, float]:
    """The runner's share of the settings a turn was handed.

    A key the runner does not apply, or an unusable value, is read from the
    environment instead. Zero is a value where the setting allows it: it turns the
    disk quota and restore points off.
    """
    return {
        key: float(value)
        for key, value in (reported_values(raw) or {}).items()
        if key in RUNNER_SETTING_KEYS and (value > 0 or HOST_SETTINGS_BY_KEY[key].minimum == 0)
    }


def _new_sandbox_storage_error(job: ClaimedJob, settings: Mapping[str, float] | None) -> str | None:
    return None if job.thread_sandbox else low_storage_error(settings)


def _serve_turn(
    *,
    handover_fd: int,
    base_url: str,
    worker_id: str,
    host: str | None,
    spare: bool = False,
) -> int:
    """Run the one turn delivered on standard input, or decline having none.

    The answer is sent after everything that can still be declined and before
    anything that cannot: only an explicit decline is requeued unspent, and an
    exit without an answer is ambiguous. ``spare`` is a child started before its
    turn was claimed; one retired without a turn skips the probe.
    """
    # A process-group signal must not end a child while its handover is ambiguous.
    _drain_on_sigterm()

    # Before anything slow: the host must not block writing a prompt into the pipe.
    raw = read_turn_input(spare=spare)
    if raw is None:
        return 0
    # Malformed measurement metadata leaves the turn unmeasured, never unrun.
    payload = None
    measurement = None
    startup = StartupStages()
    with contextlib.suppress(Exception):
        payload = decode_turn(raw)
        if payload is not None:
            bind_process(
                job_id=payload.get("job_id"),
                attempt_id=payload.get("attempt_id"),
                thread_id=payload.get("thread_id"),
            )
            startup = StartupStages(claimed=payload.get(CLAIM_KEY))
            measurement = operation_profiling.attach_selection(payload.get("_profiling"))
            startup.measurement = measurement

    # Empty input runs the full deployment canary; a real turn adopts what its host proved.
    startup.mark("preflight")
    try:
        with operation_profiling.span(measurement, "preflight"):
            backend = build_backend_from_env()
            if payload is not None:
                backend.adopt_rules_verification(payload)
            verdict = payload.get(VERDICT_KEY) if payload is not None else None
            if isinstance(backend, ContainerBackend) and adopt_verdict(backend, verdict):
                backend.check_network()
            else:
                backend.preflight()
    except Exception as exc:
        # Non-zero: the deployment check reads this status, and an image that
        # cannot run turns has to fail a rollout.
        operation_profiling.discard(measurement)
        write_handover(handover_fd, f"{HANDOVER_DECLINED} {exc}")
        return 2

    startup.mark("handover")
    if payload is None:
        operation_profiling.discard(measurement)
        write_handover(handover_fd, f"{HANDOVER_DECLINED} no turn was delivered")
        return 0
    try:
        job = ClaimedJob.from_response(payload)
    except (KeyError, TypeError, ValueError) as exc:
        operation_profiling.discard(measurement)
        write_handover(handover_fd, f"{HANDOVER_DECLINED} unusable turn ({type(exc).__name__})")
        return 0

    host_settings = _turn_host_settings(payload.get("_host_settings"))
    storage_error = _new_sandbox_storage_error(job, host_settings)
    if storage_error:
        operation_profiling.discard(measurement)
        write_handover(handover_fd, f"{HANDOVER_DECLINED} {storage_error}")
        return 2
    write_handover(handover_fd, f"{HANDOVER_ACCEPTED} {job.job_id}")
    # The settings are fixed here for the whole turn: an admin's change applies
    # to the next one.
    return run_turn(
        job,
        base_url=base_url,
        worker_id=handed_worker_id(payload, worker_id),
        backend=backend,
        host=host,
        measurement=measurement,
        host_settings=host_settings,
        startup=startup,
    )

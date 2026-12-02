"""Forget what a process remembers, so one test does not inherit another's.

Production keeps process-wide state that a running process never resets: a
host remembers every measurement it delivered, a sandbox manager the last
profiling policy it applied, the control plane the file and terminal
interactions it measured, and every process its profiling mode, cached policy
answer, run budgets and export thread, for as long as the process lives. Tests
run many of those lifetimes in one process, so they start each one afresh
here.
"""

from __future__ import annotations

from cloud_agent.measurement import operation_measurement
from cloud_agent_host import sandbox_manager_profiling_policy
from cloud_agent_host.service import measurement_sender
from cloud_agent_shared.profiling import export, policy


def forget_measurement_deliveries() -> None:
    """Forget what this process delivered and queued, and its delivery counters."""
    with measurement_sender._DELIVERY_STATE_LOCK:
        measurement_sender._DELIVERED_MEASUREMENT_IDS.clear()
        measurement_sender._IN_FLIGHT_DELIVERIES.clear()
        measurement_sender._STARTING_DELIVERIES.clear()
        measurement_sender._DELIVERY_SIZES.clear()
        measurement_sender._DELIVERY_DROPPED_COUNT = 0
        measurement_sender._DELIVERY_DRAIN_TIMEOUTS = 0
        measurement_sender._DELIVERY_PENDING_BYTES = 0


def forget_applied_profiling_policy() -> None:
    """Forget the profiling policy this sandbox manager applied."""
    sandbox_manager_profiling_policy._APPLIED.update(
        {"revision": 0, "run_id": None, "applied_at": None}
    )


def forget_profiling() -> None:
    """Forget the profiling mode, the cached policy answer and the run budgets.

    The mode and a static descriptor are read once per process, so a test
    that changes either starts here. The export thread is stopped too, after
    it has written what it held.
    """
    with policy._CACHE_LOCK:
        policy._CACHE = None
    with policy._MODE_LOCK:
        policy._MODE = None
        policy._ENV_RUN = None
        policy._ENV_RUN_READ = False
        policy._INVALID_MODE = ""
        policy._INVALID_MODE_REPORTED = False
    with policy._STORE_LOCK:
        policy._REFRESHED = 0
    with policy._BUDGET_LOCK:
        policy._BUDGETS.clear()
    close_profiling_sink()


def flush_profiling_sink(timeout: float = 2.0) -> None:
    """Wait until the records this process queued are logged and written."""
    with export._EXPORT_LOCK:
        exporter = export._EXPORTER
    if exporter is not None:
        exporter.flush(timeout)


def close_profiling_sink(timeout: float = 2.0) -> None:
    """Write what the export thread holds and stop it, if one was ever started."""
    with export._EXPORT_LOCK:
        exporter, export._EXPORTER = export._EXPORTER, None
    if exporter is not None:
        exporter.close(timeout)


def forget_measured_interactions() -> None:
    """Forget every file and terminal interaction this control plane measured."""
    with operation_measurement._INTERACTION_LOCK:
        operation_measurement._INTERACTIONS = None

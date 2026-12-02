"""Forget what a host process remembers, so one test does not inherit another's.

The measurement sender and the sandbox manager's profiling policy keep
process-wide state that a running host never resets: a host remembers every
measurement it delivered, and a sandbox manager the last policy it applied,
for as long as the process lives. Tests run many of those lifetimes in one
process, so they start each one afresh here.
"""

from __future__ import annotations

from cloud_agent_host import sandbox_manager_profiling_policy
from cloud_agent_host.service import measurement_sender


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

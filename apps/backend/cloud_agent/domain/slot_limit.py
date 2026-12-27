"""How many turns a server of the auto-scaling pool may run at once."""

from __future__ import annotations

_GIB = 1024**3
_MIN_SLOTS = 2
_MAX_SLOTS = 128


def desired_slots_v1(snapshot: object) -> tuple[int | None, str | None]:
    """Return the v1 concurrency limit: two logical CPUs and 4 GiB per turn.

    25% of the CPUs and 8 GiB are reserved for the host. Partial telemetry is no
    evidence for raising a limit.
    """
    if not isinstance(snapshot, dict):
        return None, "capacity_missing"
    logical = snapshot.get("cpu_logical_count")
    memory = snapshot.get("memory_total_bytes")
    if (
        isinstance(logical, bool)
        or not isinstance(logical, int)
        or logical <= 0
        or isinstance(memory, bool)
        or not isinstance(memory, int)
        or memory <= 0
    ):
        return None, "capacity_incomplete"
    cpu_slots = logical * 3 // 8
    memory_slots = (memory - 8 * _GIB) // (4 * _GIB)
    desired = min(cpu_slots, memory_slots, _MAX_SLOTS)
    if desired < _MIN_SLOTS:
        return None, "capacity_below_minimum"
    return desired, None

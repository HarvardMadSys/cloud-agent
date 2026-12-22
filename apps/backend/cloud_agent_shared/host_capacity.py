"""Capacity values the control plane and the host must agree on.

The machine's own readers stay in :mod:`cloud_agent_host.host_capacity`. This
module depends on the standard library alone, so the control plane can derive
the same percentages without the sandbox stack.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

#: The wire version of the heartbeat's ``capacity`` block; the control plane drops one it does not
#: know.
SCHEMA_VERSION: Final = 1

#: Names the observation method.
SOURCE: Final = "linux_host_proc_and_docker_list"

#: The remaining states, always all present. ``paused`` is not "stopped": it holds its memory.
OTHER_STATES: tuple[str, ...] = ("created", "paused", "restarting", "removing", "dead")

#: Why a CPU or memory figure is missing. Closed: the page explains each value.
CPU_MISSING_WARMING_UP: Final = "warming_up"
CPU_MISSING_COUNTER_RESET: Final = "counter_reset"
CPU_MISSING_SOURCE_UNAVAILABLE: Final = "source_unavailable"
CPU_MISSING_INVALID_SAMPLE: Final = "invalid_sample"
MEMORY_MISSING_SOURCE_UNAVAILABLE: Final = "source_unavailable"
MEMORY_MISSING_INVALID_SAMPLE: Final = "invalid_sample"


@dataclass(frozen=True)
class MemoryUsage:
    """Used memory derived from a MemTotal/MemAvailable pair."""

    used_bytes: int
    used_percent: float


def memory_usage(*, total_bytes: int | None, available_bytes: int | None) -> MemoryUsage | None:
    """Return used memory, or ``None`` when a figure is absent or the pair impossible.

    ``MemFree`` is no substitute for ``MemAvailable``: a warm page cache leaves
    almost nothing free and plenty available.
    """
    if total_bytes is None or available_bytes is None:
        return None
    if total_bytes <= 0 or available_bytes < 0 or available_bytes > total_bytes:
        return None
    used_bytes = total_bytes - available_bytes
    return MemoryUsage(used_bytes=used_bytes, used_percent=100.0 * used_bytes / total_bytes)


#: Why a storage figure is missing. ``invalid_sample`` is the control plane's verdict and
#: ``not_reported`` a runner's silence; the runner sends the others.
STORAGE_MISSING_DISABLED: Final = "disabled"
STORAGE_MISSING_UNSUPPORTED: Final = "unsupported"
STORAGE_MISSING_UNVERIFIED: Final = "unverified"
STORAGE_MISSING_SOURCE_UNAVAILABLE: Final = "source_unavailable"


@dataclass(frozen=True)
class StorageUsage:
    """Used block space: ``total - free``, as ``df`` prints it, over used plus available."""

    used_bytes: int
    used_percent: float


#: The largest integer a JavaScript client holds exactly.
MAX_STORAGE_BYTES: Final = 2**53 - 1


def storage_bytes_in_range(*, total_bytes: int, free_bytes: int, available_bytes: int) -> bool:
    """Whether a triple fits the wire range and ``available <= free <= total``."""
    return 0 <= available_bytes <= free_bytes <= total_bytes <= MAX_STORAGE_BYTES


def storage_usage(
    *, total_bytes: int | None, free_bytes: int | None, available_bytes: int | None
) -> StorageUsage | None:
    """Return used block space in the ``df`` sense, or ``None``.

    Not ``total - available``, which would count root's reserve as used. None
    when the triple is absent or invalid, or has no denominator.
    """
    if total_bytes is None or free_bytes is None or available_bytes is None:
        return None
    if not storage_bytes_in_range(
        total_bytes=total_bytes, free_bytes=free_bytes, available_bytes=available_bytes
    ):
        return None
    if total_bytes <= 0:
        return None
    used_bytes = total_bytes - free_bytes
    denominator = used_bytes + available_bytes
    if denominator <= 0:
        return None
    return StorageUsage(used_bytes=used_bytes, used_percent=100.0 * used_bytes / denominator)

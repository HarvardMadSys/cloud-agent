"""Refuse new sandbox allocations on known Docker storage pressure."""

from __future__ import annotations

from cloud_agent_host.host_capacity import StorageSample, build_storage_probe


def new_sandbox_storage_error(*, minimum_mib: float) -> str | None:
    """Why verified storage pressure refuses a new sandbox; unmeasured storage never does."""
    probe = build_storage_probe()
    sample = None if probe is None else probe.sample()
    if not isinstance(sample, StorageSample) or sample.available_bytes >= minimum_mib * 1024 * 1024:
        return None
    return (
        "new sandbox allocation declined: verified Docker writable-layer storage has "
        f"{sample.available_bytes // (1024 * 1024)} MiB available, below the "
        f"{minimum_mib:g} MiB reserve. Free storage or adjust the storage reserve setting; "
        "existing sessions can still resume."
    )

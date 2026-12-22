"""Keep environment-run lease recovery off the attempt reaper's critical path."""

from __future__ import annotations

from typing import Protocol

from cloud_agent.workers.periodic import Pass, run_every


class _EnvironmentMaintenance(Protocol):
    async def maintain_environments(self) -> None: ...


class _SnapshotMaintenance(Protocol):
    async def maintain(self) -> None: ...


ENVIRONMENT_MAINTENANCE_INTERVAL_S = 30.0


async def run_environment_maintenance(
    environments: _EnvironmentMaintenance,
    snapshots: _SnapshotMaintenance,
    *,
    interval_seconds: float = ENVIRONMENT_MAINTENANCE_INTERVAL_S,
    deadline_seconds: float = ENVIRONMENT_MAINTENANCE_INTERVAL_S,
) -> None:
    """Expire stale environment runs and retire unused snapshots periodically."""
    await run_every(
        interval_seconds,
        Pass(
            environments.maintain_environments,
            deadline_seconds=deadline_seconds,
            description="Environment maintenance sweep",
            event="agent_environment_maintenance",
        ),
        Pass(
            snapshots.maintain,
            deadline_seconds=deadline_seconds,
            description="Environment snapshot maintenance sweep",
            event="agent_environment_snapshot_maintenance",
        ),
    )

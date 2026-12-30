"""Keep environment-run lease recovery off the attempt reaper's critical path."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

ENVIRONMENT_MAINTENANCE_INTERVAL_S = 30.0


async def run_environment_maintenance(
    store: Storage,
    *,
    interval_seconds: float = ENVIRONMENT_MAINTENANCE_INTERVAL_S,
    deadline_seconds: float = ENVIRONMENT_MAINTENANCE_INTERVAL_S,
) -> None:
    """Expire stale environment runs and retire unused snapshots periodically."""
    await run_every(
        interval_seconds,
        Pass(
            store.environments.maintain_environments,
            deadline_seconds=deadline_seconds,
            description="Environment maintenance sweep",
            event="agent_environment_maintenance",
        ),
        Pass(
            store.environment_snapshots.maintain,
            deadline_seconds=deadline_seconds,
            description="Environment snapshot maintenance sweep",
            event="agent_environment_snapshot_maintenance",
        ),
    )

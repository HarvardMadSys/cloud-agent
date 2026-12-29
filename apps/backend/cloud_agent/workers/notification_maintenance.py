"""Upkeep of change markers, independently of owner reads."""

from __future__ import annotations

import asyncio
from typing import Protocol

from cloud_agent.workers.periodic import Pass, run_every


class MarkerMaintenance(Protocol):
    """Bounded retention of change markers, and their repair after a restore."""

    async def adopt_restored_markers(self) -> bool:
        """Stamp markers from another database cluster anew; whether none is left."""
        ...

    async def prune_notification_changes(self, *, limit: int = 500) -> int:
        """Delete at most the requested number of expired markers and return the count."""
        ...


BATCH_SIZE = 500
INTERVAL_S = 60.0


async def _adopt_restored_markers(maintenance: MarkerMaintenance) -> None:
    """Adopt a restored database's markers now, and again each interval until none is left."""
    left = True

    async def adopt() -> None:
        nonlocal left
        left = not await maintenance.adopt_restored_markers()

    # Longer than its four statements may take, so that Postgres names the one that was too slow.
    adoption = Pass(
        adopt,
        deadline_seconds=60.0,
        description="Restored marker adoption",
        event="agent_restored_marker_adoption",
    )
    while not await adoption() or left:
        await asyncio.sleep(INTERVAL_S)


async def run_notification_maintenance(maintenance: MarkerMaintenance) -> None:
    """Drain expired markers within each periodic pass's deadline.

    The adoption runs in a task of its own, so its failures say nothing about the pruning, which is
    what this loop's record of successful passes stands for.
    """

    async def drain() -> None:
        while await maintenance.prune_notification_changes(limit=BATCH_SIZE) >= BATCH_SIZE:
            pass

    async with asyncio.TaskGroup() as beside:
        beside.create_task(_adopt_restored_markers(maintenance))
        await run_every(
            INTERVAL_S,
            Pass(
                drain,
                deadline_seconds=10.0,
                description="Notification marker maintenance sweep",
                event="agent_notification_maintenance",
            ),
        )

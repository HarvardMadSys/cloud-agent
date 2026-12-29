"""Upkeep of change markers, independently of owner reads."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

BATCH_SIZE = 500
INTERVAL_S = 60.0


async def _adopt_restored_markers(store: Storage) -> None:
    """Adopt a restored database's markers now, and again each interval until none is left."""
    left = True

    async def adopt() -> None:
        nonlocal left
        left = not await store.notification_maintenance.adopt_restored_markers()

    # Longer than its four statements may take, so that Postgres names the one that was too slow.
    adoption = Pass(
        adopt,
        deadline_seconds=60.0,
        description="Restored marker adoption",
        event="agent_restored_marker_adoption",
    )
    while not await adoption() or left:
        await asyncio.sleep(INTERVAL_S)


async def run_notification_maintenance(store: Storage) -> None:
    """Drain expired markers within each periodic pass's deadline.

    The adoption runs in a task of its own, so its failures say nothing about the pruning, which is
    what this loop's record of successful passes stands for.
    """

    async def drain() -> None:
        prune = store.notification_maintenance.prune_notification_changes
        while await prune(limit=BATCH_SIZE) >= BATCH_SIZE:
            pass

    async with asyncio.TaskGroup() as beside:
        beside.create_task(_adopt_restored_markers(store))
        await run_every(
            INTERVAL_S,
            Pass(
                drain,
                deadline_seconds=10.0,
                description="Notification marker maintenance sweep",
                event="agent_notification_maintenance",
            ),
        )

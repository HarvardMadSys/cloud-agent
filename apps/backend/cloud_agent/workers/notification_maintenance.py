"""Upkeep of change markers, independently of owner reads."""

from __future__ import annotations

from typing import Protocol

from cloud_agent.workers.periodic import Pass, run_every


class MarkerMaintenance(Protocol):
    """Bounded retention of change markers, and their repair after a restore."""

    async def adopt_restored_markers(self) -> int:
        """Stamp markers from another database cluster anew and return the count."""
        ...

    async def prune_notification_changes(self, *, limit: int = 500) -> int:
        """Delete at most the requested number of expired markers and return the count."""
        ...


BATCH_SIZE = 500


async def run_notification_maintenance(maintenance: MarkerMaintenance) -> None:
    """Drain expired markers within each periodic pass's deadline.

    A restored database's markers are adopted once, at the start, and again each round while that
    fails.
    """
    adopted = False

    async def adopt() -> None:
        nonlocal adopted
        if not adopted:
            await maintenance.adopt_restored_markers()
            adopted = True

    async def drain() -> None:
        while await maintenance.prune_notification_changes(limit=BATCH_SIZE) >= BATCH_SIZE:
            pass

    adoption = Pass(
        adopt,
        deadline_seconds=10.0,
        description="Restored marker adoption",
        event="agent_restored_marker_adoption",
    )
    await adoption()
    await run_every(
        60.0,
        Pass(
            drain,
            deadline_seconds=10.0,
            description="Notification marker maintenance sweep",
            event="agent_notification_maintenance",
        ),
        adoption,
    )

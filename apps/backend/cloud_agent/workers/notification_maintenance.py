"""Prune expired notification change markers independently of owner reads."""

from __future__ import annotations

from typing import Protocol

from cloud_agent.workers.periodic import Pass, run_every


class NotificationPruning(Protocol):
    """Bounded retention of durable owner notification markers."""

    async def prune_notification_changes(self, *, limit: int = 500) -> int:
        """Delete at most the requested number of expired markers and return the count."""
        ...


BATCH_SIZE = 500


async def run_notification_maintenance(maintenance: NotificationPruning) -> None:
    """Drain expired markers within each periodic pass's deadline."""

    async def drain() -> None:
        while await maintenance.prune_notification_changes(limit=BATCH_SIZE) >= BATCH_SIZE:
            pass

    await run_every(
        60.0,
        Pass(
            drain,
            deadline_seconds=10.0,
            description="Notification marker maintenance sweep",
            event="agent_notification_maintenance",
        ),
    )

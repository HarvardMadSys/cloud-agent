"""Forget archived durable memories once their retention period ends."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger
from cloud_agent.workers.periodic import run_now_and_every

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

PURGE_INTERVAL_S = 3600.0


async def maintain_agent_memories(
    store: Storage, *, interval_seconds: float = PURGE_INTERVAL_S
) -> None:
    """Purge expired archives periodically."""
    await run_now_and_every(
        interval_seconds,
        store.agent_memory.purge_memories,
        lambda _exc: logger.warning("agent_memory_maintenance_failed"),
    )

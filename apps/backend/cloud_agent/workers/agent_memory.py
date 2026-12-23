"""Forget archived durable memories once their retention period ends."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger
from cloud_agent.workers.periodic import run_now_and_every

if TYPE_CHECKING:
    from cloud_agent.ports.agent_memory import AgentMemoryRepository

logger = get_logger(__name__)


async def maintain_agent_memories(
    repository: AgentMemoryRepository, *, interval_seconds: float = 3600.0
) -> None:
    """Purge expired archives periodically."""
    await run_now_and_every(
        interval_seconds,
        repository.purge_memories,
        lambda _exc: logger.warning("agent_memory_maintenance_failed"),
    )

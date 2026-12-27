"""Retention for the host-capacity history the Servers chart reads.

The heartbeat that accepts an observation writes its point; only the deletes run
here, so a slow one cannot delay a heartbeat or the reaper. A pass deletes batch
after batch while they come back full, up to its deadline.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.ports import HostCapacityRepository

logger = get_logger(__name__)

PRUNE_INTERVAL_S = 60.0
#: Rows one delete may remove, so that no lock outlives a small batch.
PRUNE_BATCH_SIZE = 2000
#: Ceiling on one delete.
PRUNE_TIMEOUT_S = 2.0
#: Longest one pass may keep deleting: a backlog drains over several passes and
#: leaves the database alone in between.
PRUNE_PASS_DEADLINE_S = 10.0


async def prune_host_capacity_history(
    store: HostCapacityRepository, *, interval_seconds: float = PRUNE_INTERVAL_S
) -> None:
    """Delete expired capacity history, one timed pass at a time, forever."""
    succeeded = pass_recorder()
    while True:
        if await _prune(store):
            succeeded()
        await asyncio.sleep(interval_seconds)


async def _prune(
    store: HostCapacityRepository,
    *,
    limit: int = PRUNE_BATCH_SIZE,
    timeout_seconds: float = PRUNE_TIMEOUT_S,
    deadline_seconds: float = PRUNE_PASS_DEADLINE_S,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Delete expired history batch by batch until it is gone, time is up, or a call fails.

    ``False`` when a call failed. Another batch starts only if its whole timeout fits before the deadline.
    """
    deadline = clock() + deadline_seconds
    removed = 0
    while (
        batch := await _prune_batch(store, limit=limit, timeout_seconds=timeout_seconds)
    ) is not None:
        removed += batch
        if batch < limit or clock() + timeout_seconds > deadline:
            break
    if removed:
        logger.info(
            "agent_host_capacity_history_pruned",
            extra={"event": "agent_host_capacity_history_pruned", "rows": removed},
        )
    return batch is not None


async def _prune_batch(
    store: HostCapacityRepository, *, limit: int, timeout_seconds: float
) -> int | None:
    """Delete one bounded batch, or log why not and answer ``None``."""
    try:
        return await asyncio.wait_for(
            store.prune_capacity_history(
                older_than_seconds=number_setting("capacity_history_retention_s"),
                limit=limit,
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        logger.warning(
            "agent_host_capacity_history_prune_timeout",
            extra={"event": "agent_host_capacity_history_prune_timeout"},
        )
        return None
    except Exception:
        logger.warning(
            "agent_host_capacity_history_prune_failed",
            exc_info=True,
            extra={"event": "agent_host_capacity_history_prune_failed"},
        )
        return None

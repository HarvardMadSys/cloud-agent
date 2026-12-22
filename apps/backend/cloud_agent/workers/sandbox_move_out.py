"""Move the groups of a Host whose lease is ending to other Hosts, one at a time.

The Host already claims nothing (the ``move_out`` admission hold). This sweep has
it stop each idle group, whose final archive records a checkpoint, and hands each
covered group over as ``cold``, for any restore-capable Host to claim.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

MOVE_OUT_SWEEP_SECONDS = 15.0
MOVE_OUT_BATCH = 50
MOVE_OUT_ACTOR = "host-move-out"


async def move_out_sandboxes(store: Storage) -> int:
    """Request each idle group's stop and hand each covered one over; count both."""
    moved = await store.sandbox.release_moving_out_groups()
    stopped = 0
    for row in await store.sandbox.sandboxes_moving_out(limit=MOVE_OUT_BATCH):
        result = await store.sandbox.request_move_out_stop(
            sandbox_id=str(row["sandbox_id"]),
            generation=int(row["generation"]),
            container_id=str(row["container_id"]),
            actor_id=MOVE_OUT_ACTOR,
        )
        if result == "accepted":
            stopped += 1
    if moved or stopped:
        logger.info(
            "host_move_out_progress",
            extra={"handed_over": len(moved), "stops_requested": stopped},
        )
    return len(moved) + stopped


async def coordinate_move_out(store: Storage) -> None:
    """Run the move-out sweep until cancelled; a failed pass waits for the next."""
    while True:
        try:
            await move_out_sandboxes(store)
        except Exception as exc:
            logger.warning("host_move_out_sweep_failed", extra={"error_type": type(exc).__name__})
        await asyncio.sleep(MOVE_OUT_SWEEP_SECONDS)

"""The loop that finishes ending residencies, whatever became of the process that began it."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from cloud_agent.application.residency import finish_ended_residencies
from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

#: A stopped turn whose host was not reached runs on until it is asked again.
RESIDENCY_ENDS_INTERVAL_S = 5.0


async def run_residency_ends(
    storage: Storage, *, interval_seconds: float = RESIDENCY_ENDS_INTERVAL_S
) -> None:
    """Repeat the pass until cancelled."""
    await run_every(
        interval_seconds,
        Pass(
            partial(finish_ended_residencies, storage),
            deadline_seconds=60.0,
            description="Ending residencies",
            event="agent_residency_ends",
        ),
    )

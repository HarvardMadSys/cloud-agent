"""The loop that keeps ended Agent access ended."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from cloud_agent.application.accounts.owner_termination import (
    ENFORCEMENT_DEADLINE_S,
    ENFORCEMENT_INTERVAL_S,
    enforce_ended_access,
)
from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


async def run_account_access_enforcement(storage: Storage) -> None:
    """Repeat the enforcement pass until cancelled."""
    await run_every(
        ENFORCEMENT_INTERVAL_S,
        Pass(
            partial(enforce_ended_access, storage),
            deadline_seconds=ENFORCEMENT_DEADLINE_S,
            description="Account access enforcement",
            event="agent_account_access_enforcement",
        ),
    )

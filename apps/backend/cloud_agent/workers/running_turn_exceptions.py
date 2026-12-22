"""The pass that keeps this process's answer to "does any account have its own cap" fresh.

Runs only in the process that owns background work, which also answers claims.
See :mod:`cloud_agent.application.running_turn_exceptions`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.application.running_turn_exceptions import (
    forget_running_turn_exceptions,
    refresh_running_turn_exceptions,
)
from cloud_agent.workers.periodic import run_every, run_pass

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

#: As often as the admin settings are read again, so an account's own cap and
#: the deployment's reach the claims equally fast.
RUNNING_TURN_EXCEPTIONS_INTERVAL_S = 5.0


async def run_running_turn_exceptions(
    storage: Storage, *, interval_seconds: float = RUNNING_TURN_EXCEPTIONS_INTERVAL_S
) -> None:
    """Read the answer now and at every interval until cancelled."""

    async def one_pass() -> None:
        await run_pass(
            lambda: refresh_running_turn_exceptions(storage.local_accounts),
            deadline_seconds=30.0,
            description="Reading whether accounts have their own running-turn cap",
            event="agent_running_turn_exceptions",
        )

    try:
        await one_pass()
        await run_every(interval_seconds, one_pass)
    finally:
        forget_running_turn_exceptions()


__all__ = ["run_running_turn_exceptions"]

"""The loop that sends administrator mail to accounts when it is due."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from cloud_agent.application.account_broadcasts import (
    BROADCAST_INTERVAL_S,
    send_due_broadcasts,
)
from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from cloud_agent.accounts.mail import AccountMailer
    from cloud_agent.storage.assembly import Storage


async def run_account_broadcasts(storage: Storage, mailer: AccountMailer) -> None:
    """Repeat the sending pass until cancelled."""
    await run_every(
        BROADCAST_INTERVAL_S,
        Pass(
            partial(send_due_broadcasts, storage.local_accounts, mailer),
            deadline_seconds=3600.0,
            description="Local account mail",
            event="agent_account_broadcasts",
        ),
    )

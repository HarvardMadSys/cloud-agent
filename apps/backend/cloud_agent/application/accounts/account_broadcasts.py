"""Sending administrator mail to accounts, one claimed broadcast at a time.

Each recipient's outcome is recorded before the next message is sent, and the claim
is held before every message, so a sender that dies leaves at most one message
unrecorded and one that stalled stops when another took its claim over.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from cloud_agent.accounts.delivery import delivery_refusal
from cloud_agent.accounts.mail import AccountMail
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.accounts.mail import AccountMailer
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.application.account_broadcasts")

BROADCAST_INTERVAL_S = 30.0
#: Recipients read per batch, and the pause between batches.
BATCH_SIZE = 50
BATCH_DELAY_S = 1.0


async def send_broadcast(
    store: Storage, mailer: AccountMailer, broadcast: dict[str, object]
) -> str:
    """Mail a claimed broadcast's pending recipients; its status, or ``claim_lost``."""
    broadcast_id = str(broadcast["id"])
    claim = str(broadcast["claim_token"])
    details = {
        "subject": str(broadcast["subject"]),
        "html": str(broadcast["body_html"]),
        "text": str(broadcast["body_text"]),
    }
    while batch := await store.local_accounts.pending_broadcast_recipients(
        broadcast_id=broadcast_id, limit=BATCH_SIZE
    ):
        for recipient in batch:
            if not await store.local_accounts.hold_broadcast_claim(
                broadcast_id=broadcast_id, claim_token=claim
            ):
                return _claim_lost(broadcast_id)
            outcome = await _deliver(mailer, recipient, details)
            if not await store.local_accounts.record_broadcast_results(
                broadcast_id=broadcast_id, claim_token=claim, outcomes=[outcome]
            ):
                return _claim_lost(broadcast_id)
        if len(batch) == BATCH_SIZE:
            await asyncio.sleep(BATCH_DELAY_S)
    status = await store.local_accounts.finish_broadcast(
        broadcast_id=broadcast_id, claim_token=claim
    )
    if status is None:
        return _claim_lost(broadcast_id)
    logger.info(
        "agent_local_broadcast_sent",
        extra={"event": "agent_local_broadcast_sent", "broadcast_id": broadcast_id},
    )
    return status


def _claim_lost(broadcast_id: str) -> str:
    """Another sender took this broadcast over; it continues, this one stops."""
    logger.warning(
        "agent_local_broadcast_claim_lost",
        extra={"event": "agent_local_broadcast_claim_lost", "broadcast_id": broadcast_id},
    )
    return "claim_lost"


async def _deliver(
    mailer: AccountMailer, recipient: dict[str, object], details: dict[str, str]
) -> tuple[str, str, str | None]:
    account_id = str(recipient["account_id"])
    if not recipient["deliverable"]:
        return account_id, "skipped", "address no longer usable"
    mail = AccountMail(kind="broadcast", to=str(recipient["email"]), details=details)
    refused = delivery_refusal(mail)
    if refused is not None:
        return account_id, "failed", refused[:500]
    if await mailer.send(mail):
        return account_id, "sent", None
    return account_id, "failed", "not confirmed by the mail server"


async def send_due_broadcasts(store: Storage, mailer: AccountMailer) -> int:
    """One pass: send every broadcast that is due; how many were sent."""
    if not mailer.configured:
        return 0
    sent = 0
    while broadcast := await store.local_accounts.claim_due_broadcast():
        await send_broadcast(store, mailer, broadcast)
        sent += 1
    return sent

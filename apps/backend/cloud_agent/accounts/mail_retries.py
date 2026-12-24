"""Account mail tried again after a failure that may pass, such as a mail server's restart.

The first attempt runs after the response. The later ones belong to the process, which drops them
when it stops, and reach the same recipient: they mail nobody whom a request did not already count.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.accounts.mail import AccountMail, AccountMailer

logger = get_logger(__name__)

#: How long each further attempt waits after the one before. A greylisting server takes a message
#: after about five minutes, and a reset link lasts an hour.
RETRY_DELAYS_S = (30.0, 120.0, 480.0)
#: Messages waiting at once; one more is given up.
MAX_WAITING = 200
#: Further attempts running at once.
MAX_RUNNING = 4

#: The waiting mail that a newer one of each kind to the same address makes useless: following
#: the older link would be refused.
_REPLACES = {
    "verify_email": frozenset({"verify_email"}),
    "reset_password": frozenset({"reset_password", "account_exists"}),
    "account_exists": frozenset({"verify_email", "reset_password", "account_exists"}),
}


class MailRetries:
    """The account mail this process still has to deliver."""

    def __init__(self) -> None:
        self._waiting: dict[asyncio.Task[None], AccountMail] = {}
        self._running = asyncio.Semaphore(MAX_RUNNING)

    async def send(self, mailer: AccountMailer, mail: AccountMail) -> None:
        """Make the first attempt, and leave any further one to the background."""
        replaced = _REPLACES.get(mail.kind, frozenset())
        for task, older in list(self._waiting.items()):
            if older.kind in replaced and older.to == mail.to:
                self._drop(task)
        if await mailer.send(mail) is not None:
            return
        if len(self._waiting) >= MAX_WAITING:
            _log_given_up(mail, attempts=1)
            return
        task = asyncio.create_task(self._retry(mailer, mail), name="account-mail-retry")
        self._waiting[task] = mail
        task.add_done_callback(self._drop)

    def _drop(self, task: asyncio.Task[None]) -> None:
        self._waiting.pop(task, None)
        task.cancel()

    async def _retry(self, mailer: AccountMailer, mail: AccountMail) -> None:
        for delay in RETRY_DELAYS_S:
            await asyncio.sleep(delay)
            async with self._running:
                sent = await mailer.send(mail)
            if sent is not None:
                return
        _log_given_up(mail, attempts=1 + len(RETRY_DELAYS_S))

    def close(self) -> None:
        """Drop what is waiting; nothing here waits for an attempt that is running."""
        for task, mail in list(self._waiting.items()):
            _log_given_up(mail, attempts=None)
            self._drop(task)


def _log_given_up(mail: AccountMail, *, attempts: int | None) -> None:
    logger.warning(
        "agent_account_mail_given_up kind=%s cause=%s",
        mail.kind,
        "shutdown" if attempts is None else f"attempts:{attempts}",
        extra={"event": "agent_account_mail_given_up", "kind": mail.kind},
    )

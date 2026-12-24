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

_pause = asyncio.sleep


class MailRetries:
    """The account mail this process still has to deliver."""

    def __init__(self) -> None:
        self._waiting: dict[asyncio.Task[None], AccountMail] = {}
        self._closed = False

    async def send(self, mailer: AccountMailer, mail: AccountMail) -> None:
        """Make the first attempt, and leave any further one to the background."""
        try:
            if await mailer.send(mail) is not None:
                return
        except asyncio.CancelledError:
            _log_given_up(mail, "shutdown")
            raise
        if self._closed or len(self._waiting) >= MAX_WAITING:
            _log_given_up(mail, "shutdown" if self._closed else "too_many_waiting")
            return
        task = asyncio.create_task(self._retry(mailer, mail), name="account-mail-retry")
        self._waiting[task] = mail
        task.add_done_callback(lambda done: self._waiting.pop(done, None))

    async def _retry(self, mailer: AccountMailer, mail: AccountMail) -> None:
        for delay in RETRY_DELAYS_S:
            await _pause(delay)
            if await mailer.send(mail) is not None:
                return
        _log_given_up(mail, "attempts")

    def close(self) -> None:
        """Drop what is waiting; nothing here waits for an attempt that is running."""
        self._closed = True
        while self._waiting:
            task, mail = self._waiting.popitem()
            task.cancel()
            _log_given_up(mail, "shutdown")


def _log_given_up(mail: AccountMail, cause: str) -> None:
    logger.warning(
        "agent_account_mail_given_up kind=%s cause=%s",
        mail.kind,
        cause,
        extra={"event": "agent_account_mail_given_up", "kind": mail.kind, "cause": cause},
    )

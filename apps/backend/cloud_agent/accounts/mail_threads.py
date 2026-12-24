"""Threads that hand mail to its server: a few for the process, which its end does not wait for."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import threading
from collections import deque
from concurrent.futures import Future
from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.accounts.mail import AccountMail

logger = get_logger(__name__)

#: Messages handed over at once in this process. Others wait for their turn, in order.
MAX_SENDING = 8


class Slots:
    """A limit that a task waits for and a thread may give back."""

    def __init__(self, count: int) -> None:
        self._lock = threading.Lock()
        self._free = count
        self._waiting: deque[Future[None]] = deque()

    async def acquire(self) -> None:
        """Take a slot, after everyone who asked before."""
        with self._lock:
            if self._free:
                self._free -= 1
                return
            turn: Future[None] = Future()
            self._waiting.append(turn)
        try:
            await asyncio.wrap_future(turn)
        except asyncio.CancelledError:
            if not turn.cancel():  # It was this one's turn already.
                self.release()
            raise

    def release(self) -> None:
        """Give a slot back, from any thread."""
        with self._lock:
            while self._waiting:
                turn = self._waiting.popleft()
                if turn.set_running_or_notify_cancel():
                    turn.set_result(None)
                    return
            self._free += 1


_slots = Slots(MAX_SENDING)


async def hand_over(mail: AccountMail, work: Callable[[], bool | None]) -> bool | None:
    """What ``work`` answers, on a thread of its own once there is a slot for it.

    Asks first whether the mail is still due (``AccountMail.due``): ``False`` when it is not,
    ``None`` when that cannot be told now.
    """
    slots = _slots
    await slots.acquire()
    try:
        due = mail.due is None or await mail.due()
    except BaseException as exc:
        slots.release()
        if not isinstance(exc, Exception):
            raise
        logger.warning(
            "agent_account_mail_check_failed kind=%s cause=%s",
            mail.kind,
            type(exc).__name__,
            extra={"event": "agent_account_mail_check_failed", "kind": mail.kind},
        )
        return None
    if not due:
        slots.release()
        logger.info(
            "agent_account_mail_dropped kind=%s",
            mail.kind,
            extra={"event": "agent_account_mail_dropped", "kind": mail.kind},
        )
        return False
    return await _run(work, slots)


async def _run(work: Callable[[], bool | None], slots: Slots) -> bool | None:
    loop = asyncio.get_running_loop()
    done: asyncio.Future[bool | None] = loop.create_future()
    context = contextvars.copy_context()

    def settle(result: bool | None, error: BaseException | None) -> None:
        if done.done():
            return
        if error is not None:
            done.set_exception(error)
        else:
            done.set_result(result)

    def run() -> None:
        result: bool | None = None
        error: BaseException | None = None
        try:
            result = context.run(work)
        except BaseException as exc:
            error = exc
        finally:
            slots.release()
        with contextlib.suppress(RuntimeError):  # The loop has closed.
            loop.call_soon_threadsafe(settle, result, error)

    try:
        threading.Thread(target=run, name="account-mail", daemon=True).start()
    except RuntimeError:  # No thread to be had.
        slots.release()
        raise
    return await done

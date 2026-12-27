"""One connection per process that listens for Postgres notifications, and sends them.

A notification is only a hint to read again; the rows stay the record. One sent
while nothing listened is gone, so every connect and every loss resets each
receiver, which wakes all of its waiters to read once and find out.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.change_wakes import NOTIFY_SQL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    import asyncpg

    from cloud_agent.workers.change_wakes import NotifyOutbox

logger = get_logger(__name__)

#: How often the idle listening connection is checked: one can die without closing.
_PING_S = 30.0
_PING_TIMEOUT_S = 10.0
_RECONNECT_S = 5.0


class Receiver(Protocol):
    """What the listener needs from each channel's signal."""

    channel: str

    def notified(self, payload: str) -> None:
        """Wake whoever waits on what ``payload`` names."""

    def reset(self, *, listening: bool) -> None:
        """The connection opened or was lost: wake every waiter to read once."""


class KeyedSignal:
    """Wake-ups by key, for a channel whose notifications name one.

    A waiter subscribes *before* it reads and consumes its wake-up *after* it
    waits, so nothing stored between a read and the next wait is missed.
    """

    channel: str

    def __init__(self) -> None:
        """Start with nobody waiting and no connection listening yet."""
        self._waiting: dict[str, set[asyncio.Event]] = {}
        #: Until a connection listens, waiters look on a short clock.
        self.listening = False

    @contextlib.contextmanager
    def subscribe(self, key: str) -> Iterator[asyncio.Event]:
        """Register a wake-up for ``key`` for as long as the block runs."""
        woken = asyncio.Event()
        self._waiting.setdefault(key, set()).add(woken)
        try:
            yield woken
        finally:
            waiting = self._waiting.get(key)
            if waiting is not None:
                waiting.discard(woken)
                if not waiting:
                    del self._waiting[key]

    @staticmethod
    async def wait(woken: asyncio.Event, timeout_s: float) -> bool:
        """Wait for a wake-up or the timeout; report which, and consume it."""
        try:
            # A zero timeout must still see a wake-up that already came.
            if not woken.is_set():
                await asyncio.wait_for(woken.wait(), timeout_s)
        except TimeoutError:
            return False
        finally:
            woken.clear()
        return True

    def notified(self, payload: str) -> None:
        """Something changed for the key ``payload`` names."""
        for woken in self._waiting.get(payload, ()):
            woken.set()

    def reset(self, *, listening: bool) -> None:
        """The connection opened or was lost: every waiter reads once to catch up."""
        self.listening = listening
        for waiting in self._waiting.values():
            for woken in waiting:
                woken.set()


async def listen(
    dsn: str, receivers: Sequence[Receiver], outbox: NotifyOutbox | None = None
) -> None:
    """Keep one connection listening on every receiver's channel until cancelled.

    It is not a pooled one: those are reset when released. It also sends what
    ``outbox`` holds, so what its own backend notified is exactly what this
    process sent, whose waiters were woken at commit; the listener drops those.
    """
    import asyncpg

    answered = pass_recorder()
    healthy = True
    while True:
        connection: asyncpg.Connection | None = None
        try:
            connection = await asyncpg.connect(dsn)
            lost = asyncio.Event()
            # Bound now: a late callback from an old connection must not end the next.
            connection.add_termination_listener(lambda _connection, lost=lost: lost.set())
            own = connection.get_server_pid()
            for receiver in receivers:
                await connection.add_listener(receiver.channel, _deliver_to(receiver, own))
            for receiver in receivers:
                receiver.reset(listening=True)
            if not healthy:
                healthy = True
                logger.info(
                    "agent_notification_listener_recovered",
                    extra={"event": "agent_notification_listener_recovered"},
                )
            await _serve(connection, lost, outbox, answered)
            raise ConnectionError("the listening connection closed")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Once per outage, not once per reconnect.
            if healthy:
                healthy = False
                logger.warning(
                    "agent_notification_listener_failed",
                    extra={
                        "event": "agent_notification_listener_failed",
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:300],
                    },
                )
        finally:
            if connection is not None and not connection.is_closed():
                # Not close(): that waits on a server that may have stopped answering.
                connection.terminate()
        for receiver in receivers:
            receiver.reset(listening=False)
        await asyncio.sleep(_RECONNECT_S)


async def _serve(
    connection: asyncpg.Connection,
    lost: asyncio.Event,
    outbox: NotifyOutbox | None,
    on_answer: Callable[[], None],
) -> None:
    """Until the connection is lost, send what the outbox holds, and ping it when idle.

    ``on_answer`` is called whenever the server answered. A failed send puts its notifications back and ends the connection.
    """
    clock = asyncio.get_running_loop().time
    answered = clock()
    while not lost.is_set():
        ready = outbox.ready if outbox is not None else None
        await _first_set((lost, ready), timeout=max(0.0, answered + _PING_S - clock()))
        if lost.is_set():
            return
        if outbox is not None and outbox.ready.is_set():
            await asyncio.sleep(outbox.delay())
            channels, payloads = outbox.take()
            try:
                await asyncio.wait_for(
                    connection.execute(NOTIFY_SQL, channels, payloads), _PING_TIMEOUT_S
                )
            except BaseException:
                outbox.restore(channels, payloads)
                raise
        else:
            await asyncio.wait_for(connection.fetchval("SELECT 1"), _PING_TIMEOUT_S)
        answered = clock()
        on_answer()


async def _first_set(events: Sequence[asyncio.Event | None], *, timeout: float) -> None:
    """Return once any of ``events`` is set, or after ``timeout``."""
    waits = [asyncio.ensure_future(event.wait()) for event in events if event is not None]
    try:
        await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for wait in waits:
            wait.cancel()


def _deliver_to(receiver: Receiver, own: int) -> Any:
    """The asyncpg callback for one channel; ``own`` is the listening backend's pid."""

    def deliver(_connection: Any, pid: int, _channel: str, payload: str) -> None:
        if pid != own:
            receiver.notified(payload)

    return deliver

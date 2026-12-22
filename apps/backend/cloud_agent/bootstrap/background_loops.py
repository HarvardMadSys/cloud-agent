"""Start the background loops, restart one that crashes, and say how each is doing.

Every loop already catches what one pass can fail with and goes on, so a loop
that ends with an exception met something its author did not expect. Leaving it
dead stops its work until somebody restarts the process. Here it is started
again, after a delay that doubles with each crash in a row up to a limit, and
an alert goes to the operator's webhook.

A coroutine can be awaited once, so a loop is given as the function that makes
one, and that function must be safe to call again: what a loop holds must be in
the database under a lease or a fence, in an object that outlives the loop, or
rebuilt at its start.

Only a crash restarts a loop. One that was cancelled or that returned has
stopped for good.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.deployment.operational_health import deliver_event
from cloud_agent.domain.backoff import doubling_backoff
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

#: Where the lifespan logs, the crash itself included.
logger = get_logger("cloud_agent.app")

#: The wait before the first restart. It doubles with each crash in a row.
RESTART_FIRST_S = 1.0
#: The longest wait: a loop that keeps crashing is tried about once a minute.
RESTART_LONGEST_S = 60.0
#: A loop that ran this long before it crashed starts the count again. Longer
#: than the interval of the loops that matter here, so that a loop crashing on
#: every pass is not taken for a healthy one.
HEALTHY_AFTER_S = 300.0

#: The event an operator's webhook is sent when a loop crashes.
LOOP_FAILED_EVENT = "background_loop_failed"


class _Timer(Protocol):
    def cancel(self) -> None: ...


@dataclass(frozen=True)
class LoopState:
    """One background loop, as an operator would ask about it."""

    name: str
    #: Running now. False while it waits to be restarted, and once it stopped.
    alive: bool
    #: When it last started.
    started_at: datetime
    #: How often it was started again after a crash, since the process started.
    restarts: int
    #: Crashed more than once in a row, and its current run has not yet lasted
    #: ``HEALTHY_AFTER_S``. Such a loop is alive between crashes, asleep before
    #: its next pass, without doing its work.
    crash_looping: bool = False

    @property
    def working(self) -> bool:
        """Whether it does its work: running, and not only between two crashes."""
        return self.alive and not self.crash_looping


@dataclass
class _Loop:
    name: str
    make: Callable[[], Coroutine[Any, Any, Any]]
    run: Callable[[Coroutine[Any, Any, Any]], asyncio.Task[Any]]
    task: asyncio.Task[Any]
    started_at: datetime
    started_clock: float
    restarts: int = 0
    #: Crashes since it last ran for ``HEALTHY_AFTER_S``.
    crashes_in_a_row: int = 0


def _call_later(delay: float, callback: Callable[[], None]) -> _Timer:
    return asyncio.get_running_loop().call_later(delay, callback)


async def _raise(error: Exception) -> None:
    raise error


class BackgroundLoops:
    """This process's background loops, by the name each was started under."""

    def __init__(
        self,
        *,
        alert: Callable[[str, dict[str, str]], Awaitable[None]] = deliver_event,
        clock: Callable[[], float] | None = None,
        call_later: Callable[[float, Callable[[], None]], _Timer] = _call_later,
    ) -> None:
        """Hold no loop yet; ``clock`` and ``call_later`` are the event loop's unless given."""
        self._alert = alert
        self._clock = clock or asyncio.get_running_loop().time
        self._call_later = call_later
        self._loops: dict[str, _Loop] = {}
        self._timers: dict[str, _Timer] = {}
        self._alerted: dict[str, float] = {}
        self._alerts: set[asyncio.Task[None]] = set()
        self._stopping = False

    def start(
        self,
        name: str,
        make: Callable[[], Coroutine[Any, Any, Any]],
        run: Callable[[Coroutine[Any, Any, Any]], asyncio.Task[Any]],
    ) -> asyncio.Task[Any]:
        """Start a loop, and start it again whenever it crashes until :meth:`stop`.

        ``make`` returns a new coroutine for each start. ``run`` makes it a
        task and stores it where shutdown finds it, so the task shutdown joins
        is always the latest one.
        """
        task = run(make())
        loop = _Loop(name, make, run, task, datetime.now(UTC), self._clock())
        self._loops[name] = loop
        task.add_done_callback(lambda done: self._ended(loop, done))
        return task

    def states(self) -> list[LoopState]:
        """Every loop this process started, in the order they were started."""
        return [
            LoopState(
                name=loop.name,
                alive=not loop.task.done(),
                started_at=loop.started_at,
                restarts=loop.restarts,
                crash_looping=loop.crashes_in_a_row > 1
                and self._clock() - loop.started_clock < HEALTHY_AFTER_S,
            )
            for loop in self._loops.values()
        ]

    def stop(self) -> None:
        """Restart nothing from now on. The running loops are shutdown's to cancel."""
        self._stopping = True
        for timer in self._timers.values():
            timer.cancel()
        self._timers.clear()
        for alert in self._alerts:
            alert.cancel()

    def _ended(self, loop: _Loop, task: asyncio.Task[Any]) -> None:
        # Anything but an Exception (SystemExit) is ending the process.
        if self._stopping or task.cancelled() or not isinstance(task.exception(), Exception):
            return
        if self._clock() - loop.started_clock >= HEALTHY_AFTER_S:
            loop.crashes_in_a_row = 0
        loop.crashes_in_a_row += 1
        delay = doubling_backoff(RESTART_FIRST_S, RESTART_LONGEST_S, loop.crashes_in_a_row)
        self._timers[loop.name] = self._call_later(delay, lambda: self._restart(loop, delay))
        alert = asyncio.get_running_loop().create_task(self._send_alert(loop.name))
        self._alerts.add(alert)
        alert.add_done_callback(self._alerts.discard)

    def _restart(self, loop: _Loop, delay: float) -> None:
        self._timers.pop(loop.name, None)
        if self._stopping:
            return
        try:
            work = loop.make()
        except Exception as exc:
            # Nobody is above a timer to catch it: count it as another crash.
            work = _raise(exc)
        loop.restarts += 1
        loop.started_at = datetime.now(UTC)
        loop.started_clock = self._clock()
        loop.task = loop.run(work)
        loop.task.add_done_callback(lambda done: self._ended(loop, done))
        logger.warning(
            "background task restarted after a crash",
            extra={
                "event": "agent_background_task_restarted",
                "loop": loop.name,
                "restarts": loop.restarts,
                "delay_seconds": delay,
            },
        )

    async def _send_alert(self, name: str) -> None:
        """Tell the operator's webhook which loop crashed, once per reminder interval.

        Never the exception: its text can hold what the loop was working on. A
        failed delivery does not count, so the next crash tries again.
        """
        try:
            last = self._alerted.get(name)
            now = self._clock()
            if last is not None and now - last < number_setting("queue_alert_cooldown_s"):
                return
            self._alerted[name] = now
            await self._alert(LOOP_FAILED_EVENT, {"loop": name})
        except Exception as exc:
            self._alerted.pop(name, None)
            # The webhook URL can hold a credential and is in the HTTP client's messages.
            logger.warning("operational alert delivery failed (%s)", type(exc).__name__)


__all__ = [
    "HEALTHY_AFTER_S",
    "LOOP_FAILED_EVENT",
    "RESTART_FIRST_S",
    "RESTART_LONGEST_S",
    "BackgroundLoops",
    "LoopState",
]

"""Start the background loops, restart one that crashes, and say how each is doing.

A loop is given as the function that makes its coroutine, and is started again by
calling it: what it holds must be in the database under a lease or a fence, in an
object that outlives the loop, or rebuilt at its start. Only a crash restarts a
loop, not a cancel or a return.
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

logger = get_logger("cloud_agent.app")

#: The wait before a restart doubles with each crash in a row, up to the longest.
RESTART_FIRST_S = 1.0
RESTART_LONGEST_S = 60.0
#: A loop that ran this long before it crashed starts the count again: longer than
#: its interval, so that one crashing on every pass is not taken for healthy.
HEALTHY_AFTER_S = 300.0


class _Timer(Protocol):
    def cancel(self) -> None: ...


@dataclass(frozen=True)
class LoopState:
    """One background loop, as an operator would ask about it."""

    name: str
    #: False while it waits to be restarted, and once it stopped.
    alive: bool
    started_at: datetime
    restarts: int
    #: Crashed more than once in a row and not healthy since: alive between
    #: crashes, without doing its work.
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
        """Start a loop, and start it again whenever it crashes until :meth:`stop`."""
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
            # Nobody is above a timer to catch it.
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

        Never the exception: its text can hold what the loop was working on.
        """
        try:
            last = self._alerted.get(name)
            now = self._clock()
            if last is not None and now - last < number_setting("queue_alert_cooldown_s"):
                return
            self._alerted[name] = now
            await self._alert("background_loop_failed", {"loop": name})
        except Exception as exc:
            self._alerted.pop(name, None)
            # Not the message: it can hold the webhook URL's credential.
            logger.warning("operational alert delivery failed (%s)", type(exc).__name__)

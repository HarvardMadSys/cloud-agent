"""Maintenance passes that repeat on a clock, each inside its own deadline."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

logger = get_logger("cloud_agent.app")


@dataclass(frozen=True)
class Pass:
    """One operation that logs its timeout or failure and never raises it.

    ``description`` starts the message; ``event`` names it, ``<event>_timeout``
    or ``<event>_failed``.
    """

    operation: Callable[[], Awaitable[object]]
    deadline_seconds: float
    description: str
    event: str

    async def __call__(self) -> bool:
        """Run the operation once inside its deadline; whether it succeeded."""
        try:
            async with asyncio.timeout(self.deadline_seconds):
                await self.operation()
            return True
        except TimeoutError:
            logger.warning(
                "%s timed out",
                self.description,
                extra={"event": f"{self.event}_timeout", "deadline_seconds": self.deadline_seconds},
            )
        except Exception:
            logger.warning(
                "%s failed",
                self.description,
                exc_info=True,
                extra={"event": f"{self.event}_failed"},
            )
        return False


async def run_now_and_every(
    interval_seconds: float,
    operation: Callable[[], Awaitable[object]],
    on_failure: Callable[[Exception], None],
) -> None:
    """Run ``operation`` now and then every ``interval_seconds`` until cancelled.

    A failure goes to ``on_failure``, called inside the ``except`` so that it may
    log with ``exc_info``, and the next run still comes.
    """
    succeeded = pass_recorder()
    while True:
        try:
            await operation()
            succeeded()
        except Exception as exc:
            on_failure(exc)
        await asyncio.sleep(interval_seconds)


async def run_every(
    interval_seconds: float, *passes: Pass, wake: asyncio.Event | None = None
) -> None:
    """Wait ``interval_seconds``, run each pass in turn, and repeat until cancelled.

    ``wake`` cuts the wait short. Set during a round, it asks for another one after it.

    A pass that fails does not keep the ones after it from running. The round is recorded as
    successful only when none did.
    """
    succeeded = pass_recorder()
    while True:
        if wake is None:
            await asyncio.sleep(interval_seconds)
        else:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), interval_seconds)
            wake.clear()
        results = [await run() for run in passes]
        if all(results):
            succeeded()

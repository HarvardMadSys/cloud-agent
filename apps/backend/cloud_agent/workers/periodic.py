"""Maintenance passes that repeat on a clock, each inside its own deadline."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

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

    async def __call__(self) -> None:
        """Run the operation once inside its deadline."""
        try:
            async with asyncio.timeout(self.deadline_seconds):
                await self.operation()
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


async def run_now_and_every(
    interval_seconds: float,
    operation: Callable[[], Awaitable[object]],
    on_failure: Callable[[Exception], None],
) -> None:
    """Run ``operation`` now and then every ``interval_seconds`` until cancelled.

    A failure goes to ``on_failure``, called inside the ``except`` so that it may
    log with ``exc_info``, and the next run still comes.
    """
    while True:
        try:
            await operation()
        except Exception as exc:
            on_failure(exc)
        await asyncio.sleep(interval_seconds)


async def run_every(interval_seconds: float, *passes: Pass) -> None:
    """Wait ``interval_seconds``, run each pass in turn, and repeat until cancelled."""
    while True:
        await asyncio.sleep(interval_seconds)
        for run in passes:
            await run()

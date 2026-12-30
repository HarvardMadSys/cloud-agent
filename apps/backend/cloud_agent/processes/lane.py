"""One process for work on untrusted bytes that would hold up or end the event loop's own."""

from __future__ import annotations

import asyncio
import contextlib
import multiprocessing
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Generic, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

In = TypeVar("In")
Out = TypeVar("Out")


class LaneFailed(Exception):
    """The lane's process ended before its work was done, took too long, or could not be started."""


class ProcessLane(Generic[In, Out]):
    """One process that does one piece of work at a time, started when first needed.

    Work that needs more memory than the machine has ends that process, not this one. It is handed
    one piece at a time, so work that ends it fails alone.
    """

    def __init__(self, work: Callable[[In], Out], *, deadline_s: float) -> None:
        """Start nothing yet; ``work`` is a module's own function, with ``deadline_s`` for each."""
        self._executor: ProcessPoolExecutor | None = None
        self._deadline_s = deadline_s
        self._work = work
        # Made on the loop that first runs something: a lock waited on is bound to it.
        self._turn: asyncio.Lock | None = None
        self._turn_loop: asyncio.AbstractEventLoop | None = None

    async def run(self, given: In) -> Out:
        """What the work makes of ``given``, done in the lane's process."""
        async with self._turn_on(asyncio.get_running_loop()):
            executor = self._executor
            try:
                if executor is None:
                    executor = self._executor = ProcessPoolExecutor(
                        max_workers=1,
                        mp_context=multiprocessing.get_context("spawn"),
                        initializer=_lane_started,
                    )
                async with asyncio.timeout(self._deadline_s):
                    return await asyncio.get_running_loop().run_in_executor(
                        executor, self._work, given
                    )
            except (BrokenExecutor, OSError, MemoryError, TimeoutError) as error:
                self._discard(executor)
                raise LaneFailed from error
            except asyncio.CancelledError:
                # Left working, the process would hold the next piece behind it.
                self._discard(executor)
                raise

    def close(self) -> None:
        """End the lane's process, if one was started."""
        executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

    def _discard(self, executor: ProcessPoolExecutor | None) -> None:
        if executor is not None and self._executor is executor:
            self._executor = None
            _end(executor)

    def _turn_on(self, loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
        if self._turn is None or self._turn_loop is not loop:
            self._turn, self._turn_loop = asyncio.Lock(), loop
        return self._turn


def _end(executor: ProcessPoolExecutor) -> None:
    """End ``executor`` and its process now, even one still working."""
    for process in list((getattr(executor, "_processes", None) or {}).values()):
        with contextlib.suppress(OSError, ValueError):
            process.kill()
    executor.shutdown(wait=False, cancel_futures=True)


def _lane_started() -> None:
    """In the lane's process: be the one the kernel ends first if memory runs out."""
    with contextlib.suppress(OSError):
        Path("/proc/self/oom_score_adj").write_text("1000")

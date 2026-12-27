"""When a background loop last ended a successful pass.

A loop that logs a failed pass and goes on never crashes, and one whose pass never ends runs too.
So each loop says itself when its work went well: it takes :func:`pass_recorder` once at its start
and calls that at the end of every pass in which nothing failed.
"""

from __future__ import annotations

import asyncio
import time
from contextvars import ContextVar, copy_context
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable


class PassRecord:
    """The last successful pass of one loop, across its restarts."""

    def __init__(self, clock: Callable[[], float]) -> None:
        """Count from now, as if a pass had just succeeded; ``clock`` measures :meth:`age`."""
        self._clock = clock
        self._task: asyncio.Task[Any] | None = None
        self.succeeded()

    def run(self, start: Callable[[], asyncio.Task[Any]]) -> asyncio.Task[Any]:
        """Start the loop's task with ``start``, so that the task records its passes here."""
        context = copy_context()
        context.run(_RECORD.set, self)
        self._task = context.run(start)
        return self._task

    def succeeded(self) -> None:
        """Note that a pass ended successfully now."""
        self._succeeded = self._clock()
        #: The same in seconds since 1970.
        self.at = time.time()

    def age(self) -> float:
        """Seconds since the last successful pass, or since the first start without one."""
        return self._clock() - self._succeeded

    def belongs_to_current_task(self) -> bool:
        """Whether the caller runs in the loop's own task."""
        return self._task is asyncio.current_task()


_RECORD: ContextVar[PassRecord | None] = ContextVar("background_loop_pass_record", default=None)


def pass_recorder() -> Callable[[], None]:
    """What the current task calls at the end of a pass in which nothing failed.

    It records nothing outside a background loop, nor in a task that a loop started beside its own:
    the passes of such a helper say nothing about the loop's work. A loop whose work is done in such
    tasks takes the recorder itself and hands it to them.
    """
    record = _RECORD.get()
    if record is None or not record.belongs_to_current_task():
        return _record_nothing
    return record.succeeded


def _record_nothing() -> None:
    return None

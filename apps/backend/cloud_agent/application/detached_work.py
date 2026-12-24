"""Work that goes on without a request, and is given time to end when the process stops.

The server waits for open requests alone. An alert about a use of the shared admin token, a
message on its way into a running turn and slow work whose client has left are kept here.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any, TypeVar

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Coroutine, Iterator

logger = get_logger("cloud_agent.app")

_T = TypeVar("_T")

#: The work under way. Held here, no task is collected before it ends.
under_way: set[asyncio.Task[Any]] = set()


def start_detached(work: Coroutine[Any, Any, _T]) -> asyncio.Task[_T]:
    """Run ``work`` as a task that shutdown gives time to end."""
    task = asyncio.create_task(work)
    under_way.add(task)
    task.add_done_callback(under_way.discard)
    return task


@contextlib.contextmanager
def finishes_at_shutdown() -> Iterator[None]:
    """Give the current task that time for as long as the block runs."""
    task = asyncio.current_task()
    assert task is not None
    under_way.add(task)
    try:
        yield
    finally:
        under_way.discard(task)


async def finish_detached_work(timeout_s: float) -> None:
    """Wait up to ``timeout_s`` for the work under way; what takes longer is left as it is."""
    if not under_way:
        return
    done, unfinished = await asyncio.wait(set(under_way), timeout=timeout_s)
    log = logger.warning if unfinished else logger.info
    log(
        "agent_detached_work_waited_for",
        extra={
            "event": "agent_detached_work_waited_for",
            "finished": len(done),
            "unfinished": len(unfinished),
        },
    )

"""One rotation of a user's provider token at a time, shared by everyone who needs it.

GitHub and GitLab refresh tokens work once, and spending one also retires the
access token it renews. So in one process every caller due a rotation shares
one, and across processes a rotation holds the account lock that connect and
disconnect take, for its claim, its provider call and its fenced write. A caller
that waits holds no pooled connection, and is never handed the current token,
which would stop working under it.

A rotation outlives the call that started it and keeps that caller's store, so
the store must be the pool-backed repository, never an account session bound to
one connection.

An MCP connection's refresh shares its rotations here too (``mcp/refresh.py``),
with a lease of its own in place of the account lock.
"""

from __future__ import annotations

import asyncio
import enum
import functools
import math
import time
from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine
    from contextlib import AbstractAsyncContextManager

logger = get_logger(__name__)

#: Room after the provider deadline for response parsing, encryption and the
#: fenced database write.
_LEASE_DB_MARGIN_S = 30
#: How often a caller tries an account lock it could not take.
_LOCK_POLL_INTERVAL_S = 0.1
_clock = time.monotonic


class Lost(enum.Enum):
    """The rotation was not this caller's to make, or the fence refused its write."""

    LOST = enum.auto()


def refresh_lease_seconds(request_timeout_s: float) -> int:
    """Keep a refresh lease live through provider I/O and its fenced write."""
    return max(1, math.ceil(request_timeout_s + _LEASE_DB_MARGIN_S))


async def when_unlocked[S, T](
    lock: Callable[[], AbstractAsyncContextManager[S | None]],
    act: Callable[[S], Awaitable[T]],
    *,
    wait_s: float,
    busy: Exception,
) -> T:
    """Rotate, connect or disconnect holding the account lock, once it is free.

    Each look is one try of the lock, on a connection held only for the try.
    After ``wait_s`` without the lock the caller gets ``busy``, to try again. A
    rotation waits as long as a lease: a longer wait means the lock changed
    hands, its holder is stuck, or others took every session there is.
    """
    give_up_at = _clock() + wait_s
    while True:
        async with lock() as session:
            if session is not None:
                return await act(session)
        if _clock() >= give_up_at:
            raise busy
        await asyncio.sleep(_LOCK_POLL_INTERVAL_S)


class SharedRotations[T]:
    """This process's rotations in flight, one per key: a user, or an MCP connection."""

    def __init__(
        self,
        name: str,
        *,
        unavailable: Callable[[str], Exception],
        interrupted: str,
        settled: tuple[type[Exception], ...],
    ) -> None:
        """``settled`` failures are every sharer's answer; after any other they rotate again."""
        self.tasks: dict[str, asyncio.Task[T]] = {}
        self._name = name
        self._unavailable = unavailable
        self._interrupted = interrupted
        self._settled = settled

    async def token(self, key: str, rotate: Callable[[], Coroutine[Any, Any, T]]) -> T:
        """The outcome of the rotation in flight for this key, or of one started now.

        Only the caller that started a failed rotation sees its failure. A
        sharer takes part in the next one, whose outcome is its answer.
        """
        rotation, started = self._join(key, rotate)
        try:
            return await self._outcome(rotation)
        except self._settled:
            raise
        except Exception as exc:
            if started:
                raise
            event = f"agent_{self._name}_rejoined"
            logger.debug(
                event, exc_info=exc, extra={"event": event, "error_type": type(exc).__name__}
            )
        rotation, _ = self._join(key, rotate)
        return await self._outcome(rotation)

    async def drain(self, *, timeout_s: float) -> tuple[int, int]:
        """Wait for the rotations still in flight; return how many finished and how many did not.

        For shutdown, while the pool their writes need is still open. A
        rotation still running when the time is up is left as it is.
        """
        loop = asyncio.get_running_loop()
        pending = [
            task for task in self.tasks.values() if not task.done() and task.get_loop() is loop
        ]
        if not pending:
            return 0, 0
        finished, running = await asyncio.wait(pending, timeout=max(timeout_s, 0.0))
        return len(finished), len(running)

    def _join(
        self, key: str, rotate: Callable[[], Coroutine[Any, Any, T]]
    ) -> tuple[asyncio.Task[T], bool]:
        loop = asyncio.get_running_loop()
        rotation = self.tasks.get(key)
        if rotation is not None and not rotation.done() and rotation.get_loop() is loop:
            return rotation, False
        rotation = loop.create_task(rotate(), name=self._name)
        self.tasks[key] = rotation
        rotation.add_done_callback(functools.partial(self._forget, key))
        return rotation, True

    def _forget(self, key: str, rotation: asyncio.Task[T]) -> None:
        if self.tasks.get(key) is rotation:
            del self.tasks[key]
        if not rotation.cancelled():
            # Retrieved here too: every caller may have gone before it ended.
            rotation.exception()

    async def _outcome(self, rotation: asyncio.Task[T]) -> T:
        """The rotation's result, with neither side's cancellation reaching the other.

        A caller that goes away must not cancel a refresh whose spent token
        only its write can save. A rotation stopped by shutdown reaches its
        callers as a retryable failure, not as their own cancellation.
        """
        try:
            return await asyncio.shield(rotation)
        except asyncio.CancelledError:
            caller = asyncio.current_task()
            if rotation.cancelled() and (caller is None or not caller.cancelling()):
                raise self._unavailable(self._interrupted) from None
            raise

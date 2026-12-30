"""How a Sandbox Manager request runs blocking work and ends its streams."""

from __future__ import annotations

import asyncio
import functools
import threading
from collections import Counter
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from cloud_agent_host.refused_call import Refused
from cloud_agent_host.session_lifecycle import MANAGER_STOPPING, SessionLeaseLost
from cloud_agent_shared.contract.manager_workspaces import TOO_MANY
from cloud_agent_shared.log_context import carry

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from concurrent.futures import Executor

    from starlette.types import Receive, Scope, Send


class _EndpointLifecycleCalls:
    """Track executor work through request cancellation and sandbox manager shutdown."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._accepting = True
        self._calls: set[asyncio.Future[Any]] = set()

    async def run(
        self,
        function: Callable[..., Any],
        /,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Admit one executor call, retaining ownership until it really exits."""
        return await self.run_on(None, function, *args, **kwargs)

    async def run_on(
        self,
        executor: Executor | None,
        function: Callable[..., Any],
        /,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Admit one call to ``executor``, or the loop's default one for ``None``."""
        loop = asyncio.get_running_loop()
        async with self._lock:
            if not self._accepting:
                raise HTTPException(status_code=503, detail=MANAGER_STOPPING)
            future = loop.run_in_executor(
                executor, carry(functools.partial(function, *args, **kwargs))
            )
            self._calls.add(future)
            future.add_done_callback(self._call_finished)
        # A cancelled request must not detach a running call from shutdown's ownership.
        return await asyncio.shield(future)

    def _call_finished(self, future: asyncio.Future[Any]) -> None:
        loop = future.get_loop()
        if not loop.is_closed():
            loop.create_task(self._discard(future))

    async def _discard(self, future: asyncio.Future[Any]) -> None:
        async with self._lock:
            self._calls.discard(future)

    async def seal_and_wait(self) -> None:
        """Reject new executor calls and wait for every admitted call to exit."""
        async with self._lock:
            self._accepting = False
            calls = tuple(self._calls)
        if calls:
            await asyncio.gather(
                *(asyncio.shield(call) for call in calls),
                return_exceptions=True,
            )
        async with self._lock:
            self._calls.difference_update(calls)


class _JoinedReads:
    """Run one read of a sandbox at a time, and answer whoever asks meanwhile with its result.

    A page asks again every few seconds, also while Docker gives no answer about its container.
    Each question would otherwise hold a thread until Docker's time limit.
    """

    def __init__(self, calls: _EndpointLifecycleCalls) -> None:
        self._calls = calls
        self._running: dict[str, asyncio.Future[Any]] = {}

    async def read(
        self, name: str, executor: Executor, function: Callable[..., Any], /, *args: Any
    ) -> Any:
        """Run the read ``name`` on ``executor``, or wait for the one of that name that runs.

        A sandbox started or registered while a read runs makes that read fail. A caller that only
        joined it may have asked after the change, so it asks once more.
        """
        joins = name in self._running
        try:
            return await self._read(name, executor, function, *args)
        except Exception as exc:
            if not joins or not _superseded(exc):
                raise
        return await self._read(name, executor, function, *args)

    async def _read(
        self, name: str, executor: Executor, function: Callable[..., Any], /, *args: Any
    ) -> Any:
        running = self._running.get(name)
        if running is None:
            running = asyncio.ensure_future(self._calls.run_on(executor, function, *args))
            self._running[name] = running
            running.add_done_callback(functools.partial(self._ended, name))
        return await asyncio.shield(running)

    def _ended(self, name: str, read: asyncio.Future[Any]) -> None:
        del self._running[name]
        if not read.cancelled():
            # Marks a failure as seen, also when every caller has gone.
            read.exception()


def _superseded(exc: Exception) -> bool:
    """Whether a read failed because its group changed, also once made an HTTP answer."""
    return isinstance(exc, SessionLeaseLost) or isinstance(exc.__cause__, SessionLeaseLost)


class _EndingStreamingResponse(StreamingResponse):
    """A streaming response that runs ``on_end`` however the response ends.

    Starlette never closes a body whose client went away, and a suspended generator's own
    cleanup waits for a garbage collector.
    """

    def __init__(
        self,
        content: AsyncIterator[str],
        *,
        on_end: Callable[[], Awaitable[None]],
        media_type: str,
        headers: dict[str, str],
    ) -> None:
        super().__init__(content, media_type=media_type, headers=headers)
        self._on_end = on_end

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._on_end()


class _Underway:
    """The names that calls work for, from their arrival until their work has really ended."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: Counter[str] = Counter()

    def __contains__(self, name: str) -> bool:
        with self._lock:
            return self._calls[name] > 0

    def tracked(self, name: str, function: Callable[..., Any]) -> Callable[..., Any]:
        """Count ``function`` from now on, as it may wait for a thread, until it has run."""
        with self._lock:
            self._calls[name] += 1

        def run(*args: Any, **kwargs: Any) -> Any:
            try:
                return function(*args, **kwargs)
            finally:
                with self._lock:
                    self._calls[name] -= 1
                    if not self._calls[name]:
                        del self._calls[name]

        return run


class _CommandSlots:
    """Admit owner commands without waiting, per workspace and per sandbox manager."""

    def __init__(self, *, total: int, per_workspace: int) -> None:
        self._lock = threading.Lock()
        self._total = total
        self._per_workspace = per_workspace
        self._running: dict[str, int] = {}

    def take(self, workspace_id: str) -> Callable[[], None]:
        """Take a slot or refuse with 429; return what gives it back, once."""
        with self._lock:
            held = self._running.get(workspace_id, 0)
            if held >= self._per_workspace or sum(self._running.values()) >= self._total:
                raise Refused(
                    TOO_MANY, "too many workspace commands are running; retry when one finishes"
                )
            self._running[workspace_id] = held + 1
        returned = False

        def give_back() -> None:
            nonlocal returned
            with self._lock:
                if returned:
                    return
                returned = True
                remaining = self._running[workspace_id] - 1
                if remaining:
                    self._running[workspace_id] = remaining
                else:
                    del self._running[workspace_id]

        return give_back

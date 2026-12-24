"""Drain retired sandbox-manager pools without interrupting borrowed calls."""

from __future__ import annotations

import asyncio
import time
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TYPE_CHECKING

import httpx

from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.owner_requests import (
    MAX_OWNER_REQUESTS,
    MAX_OWNER_REQUESTS_PER_WORKSPACE,
    WorkspaceGate,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class SandboxManagerPoolLease:
    """Count borrowers; retirement prevents any new one."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.last_used = time.monotonic()
        self.active = 0
        self.retired = False
        self._owner_gate = WorkspaceGate(MAX_OWNER_REQUESTS_PER_WORKSPACE)
        self._owner_connections = asyncio.Semaphore(MAX_OWNER_REQUESTS)
        self._drained = asyncio.Event()
        self._drained.set()

    @asynccontextmanager
    async def borrow(
        self, places: str | None = None, timeout: float | None = None
    ) -> AsyncIterator[httpx.AsyncClient]:
        """Hold the connection pool until this response has been consumed.

        An owner's request first waits, at most ``timeout`` seconds, for one of its chat's
        ``places`` and one of the server's. So such requests never hold every connection.
        """
        self._refuse_retired()
        async with AsyncExitStack() as held:
            if places is not None:
                try:
                    async with asyncio.timeout(timeout):
                        await held.enter_async_context(self._owner_gate.enter(places))
                        await held.enter_async_context(self._owner_connections)
                except TimeoutError as exc:
                    raise httpx.PoolTimeout("earlier owners' requests did not end") from exc
                # The host may have been removed or moved during the wait.
                self._refuse_retired()
            self.active += 1
            self.last_used = time.monotonic()
            self._drained.clear()
            try:
                yield self.client
            finally:
                self.active -= 1
                self.last_used = time.monotonic()
                if not self.active:
                    self._drained.set()

    def _refuse_retired(self) -> None:
        if self.retired:
            raise SandboxManagerError(
                503, "The owning host connection was retired. Retry the request."
            )

    async def aclose(self) -> None:
        """Wait for current borrowers before releasing the sockets."""
        await self._drained.wait()
        await self.client.aclose()

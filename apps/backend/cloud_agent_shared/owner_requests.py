"""How many of the chats' own requests a server takes at once.

An owner's file and terminal requests wait for programs in the chat's sandbox. The Sandbox Manager
keeps their threads, and the control plane the connections they wait on, apart from all others.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

#: Owners' file and terminal requests at once: eight chats at their own limit, and well below the
#: hundred connections of the control plane's pool to a server. One past either limit waits.
MAX_OWNER_REQUESTS = 64
#: Room for an input to each of a chat's four terminals, a listing, an open file and pictures.
MAX_OWNER_REQUESTS_PER_WORKSPACE = 8


class WorkspaceGate:
    """Give one workspace a few places; its further calls wait for one on the event loop.

    Waiting there takes no thread and no connection. Only the loop's own thread uses it.
    """

    def __init__(self, per_workspace: int) -> None:
        self._per_workspace = per_workspace
        self._open: dict[str, tuple[asyncio.Semaphore, int]] = {}

    @contextlib.asynccontextmanager
    async def enter(self, workspace_id: str) -> AsyncIterator[None]:
        """Hold one of the workspace's places until the block ends."""
        places, users = self._open.get(workspace_id) or (asyncio.Semaphore(self._per_workspace), 0)
        self._open[workspace_id] = (places, users + 1)
        try:
            async with places:
                yield
        finally:
            places, users = self._open.pop(workspace_id)
            if users > 1:
                self._open[workspace_id] = (places, users - 1)

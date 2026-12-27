"""One listing of a user's repositories at a time, which outlasts the requests that wait for it.

A listing asks GitHub for each of the user's installations, up to ten pages one after the other,
and an installation is remembered only once all its pages are here. A request that stops waiting
must not end it: one that takes longer than any request waits would never be remembered.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

#: The longest one listing may take. The installations that answered by then are remembered.
LISTING_BOUND_S = 120.0


class RepositoryListings[T]:
    """The listings in flight, one per user."""

    def __init__(self) -> None:
        """Start with none."""
        self._running: dict[str, asyncio.Task[T]] = {}

    async def read(self, user_id: str, read: Callable[[], Coroutine[Any, Any, T]]) -> T:
        """What this user's listing in flight finds, or one started now.

        A caller that goes away leaves it running. Where the user's connection changes meanwhile,
        the caller gets the listing made after that change.
        """
        while True:
            listing = self._join(user_id, read)
            try:
                return await asyncio.shield(listing)
            except asyncio.CancelledError:
                caller = asyncio.current_task()
                if not listing.cancelled() or (caller is not None and caller.cancelling()):
                    raise

    def forget(self, user_id: str) -> None:
        """End this user's listing, which began before their connection changed."""
        listing = self._running.get(user_id)
        # A listing that finds the authorization revoked forgets the user itself.
        if listing is None or listing is asyncio.current_task():
            return
        del self._running[user_id]
        listing.cancel()

    async def aclose(self) -> None:
        """End every listing, for shutdown."""
        listings = list(self._running.values())
        self._running.clear()
        for listing in listings:
            listing.cancel()
        await asyncio.gather(*listings, return_exceptions=True)

    def _join(self, user_id: str, read: Callable[[], Coroutine[Any, Any, T]]) -> asyncio.Task[T]:
        running = self._running.get(user_id)
        if running is not None and not running.done():
            return running
        listing = asyncio.create_task(self._bounded(read), name="github_repository_listing")
        self._running[user_id] = listing

        def ended(done: asyncio.Task[T]) -> None:
            if self._running.get(user_id) is done:
                del self._running[user_id]
            if not done.cancelled():
                done.exception()  # Retrieved here too: every caller may have gone.

        listing.add_done_callback(ended)
        return listing

    @staticmethod
    async def _bounded(read: Callable[[], Coroutine[Any, Any, T]]) -> T:
        async with asyncio.timeout(LISTING_BOUND_S):
            return await read()

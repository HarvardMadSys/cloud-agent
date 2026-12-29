"""One listing of a user's repositories at a time, which outlasts the requests that wait for it.

A listing asks GitHub for each of the user's installations, up to ten pages one after the other,
and an installation is remembered only once all its pages are here. A request that stops waiting
must not end it: one that takes longer than any request waits would never be remembered.

A listing that failed is kept for a while too, and answers the reads that follow: one that asked
GitHub again each time would say that the repositories are still being read for as long as GitHub
does not answer.

The last answer that did not fail is kept beside it, to show while a new listing runs. It is no evidence of
access, which every task and credential checks for itself.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent.source_control.github_cache import RepositoryCache
from cloud_agent.source_control.source_control import SourceControlError

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from cloud_agent.source_control.github_refusals import Withheld

#: The longest one listing may take. The installations that answered by then are remembered.
LISTING_BOUND_S = 120.0
#: How long a listing that failed answers for the next one, unless its user asks GitHub again. A
#: page that waits for the listing looks more often than this, and has to find it.
FAILED_KEPT_S = 30.0
#: How long the last settled answer is kept to be shown. Another control plane process does not hear
#: that the connection changed, and may show it until then.
LAST_KEPT_S = 300.0


class Listing(NamedTuple):
    """What GitHub said of one user's repositories."""

    repositories: set[str]
    #: The user has to connect GitHub again.
    reconnect: bool
    #: GitHub answered for them all.
    complete: bool
    #: The organizations that keep their repositories back, each with the reason. Empty where
    #: GitHub did not answer for another one.
    withheld: tuple[Withheld, ...] = ()

    @property
    def settled(self) -> bool:
        """Whether asking again soon finds the same: only withheld repositories are missing."""
        return self.complete or bool(self.withheld)


class RepositoryListings:
    """The listings in flight, one per user, and what is kept of the last ones."""

    def __init__(self) -> None:
        """Start with none."""
        self._running: dict[str, asyncio.Task[Listing]] = {}
        self._failed = RepositoryCache[str, asyncio.Task[Listing]]("failed_listings")
        self._last = RepositoryCache[str, Listing]("last_listings")

    async def read(self, user_id: str, read: Callable[[], Coroutine[Any, Any, Listing]]) -> Listing:
        """What this user's listing in flight finds, or one that just failed, or one started now.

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

    def running(self, user_id: str) -> bool:
        """Whether a listing for this user is still on its way, or has only just ended."""
        return user_id in self._running

    def last(self, user_id: str) -> Listing | None:
        """This user's last settled answer, since their connection last changed."""
        return self._last.get(user_id, ttl=LAST_KEPT_S)

    def remember(self, user_id: str, listing: Listing) -> None:
        """Keep a settled answer to show while the next listing runs."""
        self._last.remember(user_id, listing, ttl=LAST_KEPT_S)

    def retry(self, user_id: str) -> None:
        """Let the next read ask GitHub again where this user's last listing failed."""
        self._failed.pop(user_id)

    def forget(self, user_id: str) -> None:
        """Drop this user's answers, and end their listing, from before their connection changed."""
        self._last.pop(user_id)
        self._failed.pop(user_id)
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

    def _join(
        self, user_id: str, read: Callable[[], Coroutine[Any, Any, Listing]]
    ) -> asyncio.Task[Listing]:
        running = self._running.get(user_id)
        # One that has ended answers too, until ``ended`` below has run for it.
        if running is not None and not running.cancelled():
            return running
        failed = self._failed.get(user_id, ttl=FAILED_KEPT_S)
        if failed is not None:
            return failed
        listing = asyncio.create_task(self._bounded(read), name="github_repository_listing")
        self._running[user_id] = listing

        def ended(done: asyncio.Task[Listing]) -> None:
            current = self._running.get(user_id) is done
            if current:
                del self._running[user_id]
            if done.cancelled():
                return
            error = done.exception()  # Retrieved here too: every caller may have gone.
            # A connection that cannot be read is not GitHub's failure, and is found at once.
            failed = not done.result().settled if error is None else True
            if current and failed and not isinstance(error, SourceControlError):
                self._failed.remember(user_id, done, ttl=FAILED_KEPT_S)

        listing.add_done_callback(ended)
        return listing

    @staticmethod
    async def _bounded(read: Callable[[], Coroutine[Any, Any, Listing]]) -> Listing:
        async with asyncio.timeout(LISTING_BOUND_S):
            return await read()

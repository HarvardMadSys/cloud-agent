"""Building what ended attempts lack, one window of them at a time.

The repositories that keep something for every ended attempt share this: each says which attempts of
a window lack it, and how one is built.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.attempt_summaries import SummaryPass

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

logger = get_logger(__name__)

#: A database that does not answer, which says nothing about the attempt being built.
_NO_DATABASE = (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, OSError)


class AttemptSettler:
    """Goes through windows of attempts and builds for each what it lacks."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        *,
        lacking: Callable[[Any, int | None, int], Awaitable[Sequence[Any]]],
        build: Callable[[Any, Any], Awaitable[None]],
        failure: str,
    ) -> None:
        """Share the existing pool.

        ``lacking(conn, before, window)`` gives the window's ended attempts that lack something,
        newest first. Every row has the window's ``oldest`` attempt and its number of
        ``attempts``. There is one at least, whose ``attempt_id`` is null when nothing lacks; the
        others also have ``event_seq``, the attempt's newest event. ``build(conn, row)`` builds
        what one of them lacks. ``failure`` is logged when that raises.
        """
        self._pool = pool
        self._lacking = lacking
        self._build = build
        self._failure = failure
        #: Attempts that failed or were cut short, and their newest event then: left alone until
        #: they have another, or one would hold up those behind it on every pass.
        self._given_up: dict[int, int] = {}

    async def settle(self, *, before: int | None, window: int, max_events: int) -> SummaryPass:
        """See :meth:`cloud_agent.ports.attempt_summaries.AttemptSummaries.settle`."""
        async with self._pool.acquire() as conn:
            rows = await self._lacking(conn, before, window)
        stale = [
            row
            for row in rows
            if row["attempt_id"] is not None
            and self._given_up.get(row["attempt_id"]) != row["event_seq"]
        ]
        events = done = 0
        for row in stale:
            if events >= max_events:
                break
            # A connection for each attempt: a backlog must not keep one from the requests.
            async with self._pool.acquire() as conn:
                # Before it starts, so that one the pass's deadline cancels is given up too.
                self._given_up[row["attempt_id"]] = row["event_seq"]
                try:
                    await self._build(conn, row)
                except _NO_DATABASE:
                    del self._given_up[row["attempt_id"]]
                    raise
                except Exception:
                    logger.warning(
                        self._failure, exc_info=True, extra={"attempt_id": row["attempt_id"]}
                    )
                else:
                    del self._given_up[row["attempt_id"]]
            events += int(row["event_seq"])
            done += 1
        return SummaryPass(
            events=events,
            attempts=done,
            settled=done == len(stale),
            oldest=rows[0]["oldest"] if rows[0]["attempts"] == window else None,
        )

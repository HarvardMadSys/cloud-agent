"""A pool that counts what the stale-event read costs.

:class:`MeasuredPool` wraps a real pool and counts repository statements, and
the rows they return, into a dict from :func:`new_measurements`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


class _MeasuredConnection:
    """Count repository statements and rows returned by the stale-event read."""

    def __init__(
        self,
        connection: Any,
        measurements: dict[str, int],
        after_first_event_page: Callable[[], Awaitable[None]] | None,
    ) -> None:
        self._connection = connection
        self._measurements = measurements
        self._after_first_event_page = after_first_event_page

    async def fetch(self, query: str, *args: Any):
        self._measurements["queries"] += 1
        rows = await self._connection.fetch(query, *args)
        if "thread_stats_stale_events" in query:
            self._measurements["event_rows"] += len(rows)
            self._measurements["event_pages"] += 1
            self._measurements["max_event_rows"] = max(
                self._measurements["max_event_rows"], len(rows)
            )
            hook, self._after_first_event_page = self._after_first_event_page, None
            if hook is not None:
                await hook()
        return rows

    async def execute(self, query: str, *args: Any):
        self._measurements["queries"] += 1
        return await self._connection.execute(query, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


class _MeasuredAcquire:
    def __init__(
        self,
        pool: Any,
        measurements: dict[str, int],
        after_first_event_page: Callable[[], Awaitable[None]] | None,
    ) -> None:
        self._pool = pool
        self._measurements = measurements
        self._after_first_event_page = after_first_event_page
        self._context: Any = None

    async def __aenter__(self) -> _MeasuredConnection:
        self._context = self._pool.acquire()
        connection = await self._context.__aenter__()
        return _MeasuredConnection(
            connection,
            self._measurements,
            self._after_first_event_page,
        )

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._context.__aexit__(*exc)


class MeasuredPool:
    def __init__(
        self,
        pool: Any,
        measurements: dict[str, int],
        *,
        after_first_event_page: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._pool = pool
        self._measurements = measurements
        self._after_first_event_page = after_first_event_page

    def acquire(self) -> _MeasuredAcquire:
        hook, self._after_first_event_page = self._after_first_event_page, None
        return _MeasuredAcquire(self._pool, self._measurements, hook)


def new_measurements() -> dict[str, int]:
    return {"queries": 0, "event_rows": 0, "event_pages": 0, "max_event_rows": 0}

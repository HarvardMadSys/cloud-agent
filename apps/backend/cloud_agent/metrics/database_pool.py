"""Time how long callers wait for a pooled database connection."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import asyncpg
from asyncpg.pool import PoolAcquireContext
from prometheus_client import Histogram
from prometheus_client.core import GaugeMetricFamily

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

    from prometheus_client.core import Metric

    from cloud_agent.ports.metrics import MetricsQueries

POOL_WAIT = Histogram(
    "cloud_agent_db_pool_acquire_wait_seconds",
    "Time a caller waited for a pooled database connection, failed waits included.",
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5, 10, 30),
    registry=None,
)


class _TimedAcquire(PoolAcquireContext):
    """asyncpg's acquire context, with its wait recorded."""

    __slots__ = ()

    async def __aenter__(self) -> Any:
        started = time.perf_counter()
        try:
            return await super().__aenter__()
        finally:
            POOL_WAIT.observe(time.perf_counter() - started)

    def __await__(self) -> Generator[Any, Any, Any]:
        started = time.perf_counter()
        try:
            return (yield from super().__await__())
        finally:
            POOL_WAIT.observe(time.perf_counter() - started)


class _TimedPool(asyncpg.Pool):
    """A connection pool that records each wait for a connection in ``POOL_WAIT``.

    The pool's own ``fetch``, ``execute`` and the like acquire through
    :meth:`acquire` as well, so they are recorded too.
    """

    __slots__ = ()

    def acquire(self, *, timeout: float | None = None) -> PoolAcquireContext:
        """Acquire a connection, as :meth:`asyncpg.Pool.acquire` does."""
        return _TimedAcquire(self, timeout)


def time_acquires(pool: asyncpg.Pool) -> None:
    """Record each wait for a connection of ``pool`` in ``POOL_WAIT`` from now on.

    ``asyncpg.create_pool`` takes no pool class, and the class alone has none
    of its defaults, so the pool it made is given the subclass, which adds one
    method and no state. A stand-in that is no asyncpg pool is left alone.
    """
    if type(pool) is asyncpg.Pool:
        pool.__class__ = _TimedPool


class PoolGauges:
    """How much of the connection pool is taken now, read at each scrape."""

    def __init__(self, source: MetricsQueries) -> None:
        """Report the pool behind ``source``."""
        self._source = source

    def describe(self) -> list[Metric]:
        """Nothing up front, so registering does not collect."""
        return []

    def collect(self) -> Iterator[Metric]:
        """The two gauges. Asks the database nothing."""
        pool = self._source.pool_usage()
        yield GaugeMetricFamily(
            "cloud_agent_db_pool_connections_in_use",
            "Pooled database connections taken now.",
            value=pool.in_use,
        )
        yield GaugeMetricFamily(
            "cloud_agent_db_pool_connections_max",
            "Pooled database connections there can be.",
            value=pool.size,
        )


__all__ = ["POOL_WAIT", "PoolGauges", "time_acquires"]

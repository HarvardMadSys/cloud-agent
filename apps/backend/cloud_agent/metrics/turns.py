"""Queue, turn and Host values, from one cached read of the database.

A scrape asks for the values and at most one read per :data:`READ_TTL_S`
answers, however many scrapers there are. Nothing is read while nobody scrapes.

**Turns are counted by comparing reads.** A turn ends on many paths (its Host
reports it, its owner cancels it, a sweep fails it, its sandbox is lost), and
all of them end in its row. Each read reports what is unfinished, what was at
the read before, and what was created in between, so a turn is counted once
whichever path ended it, and no new index or column is needed. The counts live
in this process and restart from zero with it, which Prometheus's ``rate`` and
``increase`` allow for. They miss a turn that ended while no control plane was
running, or between the last read of one process and the first of the next; one
whose row was deleted before a read saw it end; and, when nothing scraped for
over an hour, one that began and ended in the part of that gap before the last
hour.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import TYPE_CHECKING

from prometheus_client import Counter, Histogram
from prometheus_client.core import GaugeMetricFamily

from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.logging_utils import get_logger
from cloud_agent.metrics.database_pool import PoolGauges
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from prometheus_client import CollectorRegistry
    from prometheus_client.core import Metric

    from cloud_agent.domain.metrics import DeploymentReading
    from cloud_agent.ports.metrics import MetricsQueries

logger = get_logger(__name__)

#: How long one read answers every scrape.
READ_TTL_S = 10.0
#: How long a scrape waits for a read, below Prometheus's own limit of 10 s.
READ_TIMEOUT_S = 5.0
#: A row carries the time its transaction began and appears when that commits.
#: Each read looks this much further back than the last, to find late ones.
COMMIT_DELAY = timedelta(seconds=60)


class DeploymentMetrics:
    """The last read as gauges, and the counts kept from read to read."""

    def __init__(self, source: MetricsQueries, registry: CollectorRegistry) -> None:
        """Register this deployment's metrics, read from ``source``, in ``registry``."""
        self._source = source
        self._reading: DeploymentReading | None = None
        self._available = False
        self._read_at: float | None = None
        self._task: asyncio.Task[None] | None = None
        #: When the first read was: nothing before it is counted.
        self._baseline: datetime | None = None
        self._unfinished: set[str] = set()
        self._ended: set[str] = set()
        self._started: set[str] = set()
        self._finished = Counter(
            "cloud_agent_turns_finished_total",
            "Turns that ended, by result, since this process began to be scraped.",
            ("result",),
            registry=registry,
        )
        for state in TERMINAL_STATES:
            self._finished.labels(state)
        self._start_wait = Histogram(
            "cloud_agent_turn_start_wait_seconds",
            "Time from when a turn could start to when a Host first took it.",
            buckets=(1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600),
            registry=registry,
        )
        registry.register(self)

    async def refresh(self) -> None:
        """Have a read no older than the TTL, or mark the values unavailable.

        Never raises. The read is a task of its own that a scrape stops
        waiting for, so a database that does not even answer a cancellation
        holds up no scrape, and the next scrape joins that read rather than
        taking another connection.
        """
        if self._task is None:
            if self._read_at is not None and time.monotonic() - self._read_at < READ_TTL_S:
                return
            self._task = asyncio.create_task(self._read())
        done, _ = await asyncio.wait({self._task}, timeout=READ_TIMEOUT_S + 1)
        if not done:
            self._mark_unavailable(None)

    async def close(self) -> None:
        """Stop a read still running, before the pool it uses closes."""
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait({self._task})

    async def _read(self) -> None:
        try:
            async with asyncio.timeout(READ_TIMEOUT_S):
                reading = await self._source.read_deployment(
                    since=self._since(),
                    followed=self._unfinished,
                    max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
                    running_turn_exceptions=running_turn_exceptions_may_exist(),
                )
            self._count(reading)
            self._reading = reading
            self._available = True
        except Exception as exc:
            self._mark_unavailable(exc)
        finally:
            # A failure is kept for the TTL too: an outage costs one try per TTL.
            self._read_at = time.monotonic()
            self._task = None

    def _mark_unavailable(self, exc: Exception | None) -> None:
        if self._available or self._read_at is None:
            logger.warning(
                "metrics_read_failed", exc_info=exc, extra={"event": "metrics_read_failed"}
            )
        self._available = False

    def _since(self) -> datetime | None:
        if self._baseline is None or self._reading is None:
            return None
        return max(self._baseline, self._reading.read_at - COMMIT_DELAY)

    def _count(self, reading: DeploymentReading) -> None:
        """Count what changed since the last read, and follow what is unfinished.

        A turn that ended stays in ``_ended`` while reads still report it, so
        the overlap between two reads counts it once; ``_started`` likewise.
        """
        if self._baseline is None:
            self._baseline = reading.read_at
        unfinished, ended, started = set(), set(), set()
        for turn in reading.turns:
            if turn.start_wait_s is not None or turn.turn_id in self._started:
                started.add(turn.turn_id)
                if turn.turn_id not in self._started and turn.start_wait_s is not None:
                    self._start_wait.observe(turn.start_wait_s)
            if turn.state not in TERMINAL_STATES:
                unfinished.add(turn.turn_id)
                continue
            ended.add(turn.turn_id)
            if turn.turn_id not in self._ended:
                self._finished.labels(turn.state).inc()
        self._unfinished, self._ended, self._started = unfinished, ended, started

    def describe(self) -> list[Metric]:
        """Nothing up front, so registering does not collect."""
        return []

    def collect(self) -> Iterator[Metric]:
        """The gauges: those of the database only while its last read succeeded."""
        yield from PoolGauges(self._source).collect()
        # One reference: a read may finish on the event loop meanwhile.
        reading = self._reading if self._available else None
        if reading is not None:
            yield from _deployment_gauges(reading)


def _deployment_gauges(reading: DeploymentReading) -> Iterator[Metric]:
    yield GaugeMetricFamily(
        "cloud_agent_queued_turns",
        "Queued turns that wait for a Host.",
        value=reading.queued,
    )
    yield GaugeMetricFamily(
        "cloud_agent_oldest_queued_turn_age_seconds",
        "How long the turn that has waited longest for a Host has waited; 0 when none waits.",
        value=reading.oldest_wait_s,
    )
    # A gauge whose agreed name ends as a counter's does; the text format allows it.
    slots = GaugeMetricFamily(
        "cloud_agent_host_slots_total", "Slots a connected Host may fill.", labels=("host",)
    )
    used = GaugeMetricFamily(
        "cloud_agent_host_slots_used", "Slots a connected Host has filled.", labels=("host",)
    )
    for host in reading.hosts:
        used.add_metric((host.host,), host.used)
        if host.slots is not None:
            slots.add_metric((host.host,), host.slots)
    yield slots
    yield used


__all__ = ["DeploymentMetrics"]

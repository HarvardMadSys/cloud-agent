"""Queue, turn and Host values, from cached reads of the database.

Turns are counted by comparing reads: each reports what is unfinished, what was at the
read before, and what was created in between, so a turn is counted once whichever path
ended it. The counts restart from zero with the process, which ``rate`` allows for, and
miss a turn that ended while no control plane was reading.

``increase`` does not count the value that a series first appears with. A Host's counts are
therefore 0 in the first scrape that has them, and a turn that ended there before is counted
at the next read.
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
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING
from cloud_agent.logging_utils import get_logger
from cloud_agent.metrics.background_queues import queue_gauges
from cloud_agent.metrics.database_pool import PoolGauges
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator
    from datetime import datetime

    from prometheus_client import CollectorRegistry
    from prometheus_client.core import Metric

    from cloud_agent.domain.metrics import DeploymentReading, QueueFigures
    from cloud_agent.ports.metrics import MetricsQueries

logger = get_logger(__name__)

#: How long one read answers every scrape.
READ_TTL_S = 10.0
#: How long a scrape waits for a read, below Prometheus's own limit of 10 s.
READ_TIMEOUT_S = 5.0
#: The same for the background queues. Every scrape waits for both reads, so this one, which no
#: other value needs, gets less.
BACKGROUND_QUEUES_TIMEOUT_S = 3.0
#: A row carries the time its transaction began: each read looks this much further back than the
#: last, to find late commits.
COMMIT_DELAY = timedelta(seconds=60)
#: The ``host`` of a turn that ended without an attempt.
NO_HOST = ""


class _CachedRead:
    """A read that answers every scrape for the TTL, and whose failure is its own."""

    def __init__(
        self, read: Callable[[], Awaitable[None]], timeout_s: float, *, failure: str
    ) -> None:
        """Run ``read`` for at most ``timeout_s``; ``failure`` is the event logged when it fails."""
        self._read = read
        self._timeout_s = timeout_s
        self._failure = failure
        #: Whether the last read succeeded.
        self.available = False
        self._read_at: float | None = None
        self._task: asyncio.Task[None] | None = None

    async def refresh(self) -> None:
        """Have a read no older than the TTL, or mark its values unavailable; never raises.

        The read is a task of its own, so a database that does not answer a cancellation holds up
        no scrape, and the next scrape joins that read.
        """
        if self._task is None:
            if self._read_at is not None and time.monotonic() - self._read_at < READ_TTL_S:
                return
            self._task = asyncio.create_task(self._run())
        done, _ = await asyncio.wait({self._task}, timeout=self._timeout_s + 1)
        if not done:
            self._mark_unavailable(None)

    async def close(self) -> None:
        """Stop a read still running."""
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait({self._task})

    async def _run(self) -> None:
        try:
            async with asyncio.timeout(self._timeout_s):
                await self._read()
            self.available = True
        except Exception as exc:
            self._mark_unavailable(exc)
        finally:
            # A failure is kept for the TTL too: an outage costs one try per TTL.
            self._read_at = time.monotonic()
            self._task = None

    def _mark_unavailable(self, exc: Exception | None) -> None:
        if self.available or self._read_at is None:
            logger.warning(self._failure, exc_info=exc, extra={"event": self._failure})
        self.available = False


class DeploymentMetrics:
    """The last reads as gauges, and the counts kept from read to read."""

    def __init__(self, source: MetricsQueries, registry: CollectorRegistry) -> None:
        """Register this deployment's metrics, read from ``source``, in ``registry``."""
        self._source = source
        self._reading: DeploymentReading | None = None
        self._queues: tuple[QueueFigures, ...] = ()
        self._deployment = _CachedRead(
            self._read_deployment, READ_TIMEOUT_S, failure="metrics_read_failed"
        )
        self._background = _CachedRead(
            self._read_background_queues,
            BACKGROUND_QUEUES_TIMEOUT_S,
            failure="background_queues_read_failed",
        )
        #: When the first read was: nothing before it is counted.
        self._baseline: datetime | None = None
        self._unfinished: set[str] = set()
        self._ended: set[str] = set()
        self._started: set[str] = set()
        self._finished = Counter(
            "cloud_agent_turns_finished_total",
            "Turns that ended, by result and the Host of their last attempt, since this process "
            "began to be scraped.",
            ("result", "host"),
            registry=registry,
        )
        #: The Hosts whose counts the endpoint has.
        self._counted_hosts: set[str] = set()
        self._start_at_zero({NO_HOST})
        self._start_wait = Histogram(
            "cloud_agent_turn_start_wait_seconds",
            "Time from when a turn could start to when a Host first took it.",
            buckets=(1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600),
            registry=registry,
        )
        registry.register(self)

    async def refresh(self) -> None:
        """Have reads no older than the TTL, or mark their values unavailable; never raises.

        The two run side by side, and neither waits for the other or fails with it.
        """
        await asyncio.gather(self._deployment.refresh(), self._background.refresh())

    async def close(self) -> None:
        """Stop the reads still running, before the pool they use closes."""
        await asyncio.gather(self._deployment.close(), self._background.close())

    async def _read_deployment(self) -> None:
        reading = await self._source.read_deployment(
            since=self._since(),
            followed=self._unfinished,
            max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
            running_turn_exceptions=running_turn_exceptions_may_exist(),
        )
        self._count(reading)
        self._reading = reading

    async def _read_background_queues(self) -> None:
        self._queues = await self._source.read_background_queues(
            max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING)
        )

    def _since(self) -> datetime | None:
        if self._baseline is None or self._reading is None:
            return None
        return max(self._baseline, self._reading.read_at - COMMIT_DELAY)

    def _start_at_zero(self, hosts: set[str]) -> set[str]:
        """Give each of ``hosts`` that has no counts yet a 0 for every result; return those."""
        new = hosts - self._counted_hosts
        for host in new:
            for state in TERMINAL_STATES:
                self._finished.labels(state, host)
        self._counted_hosts |= new
        return new

    def _count(self, reading: DeploymentReading) -> None:
        """Count what changed since the last read, and follow what is unfinished.

        ``_ended`` and ``_started`` keep a turn while reads still report it, so overlaps count once.
        """
        if self._baseline is None:
            self._baseline = reading.read_at
        new_hosts = self._start_at_zero(
            {slots.host for slots in reading.hosts}
            | {turn.host for turn in reading.turns if turn.host is not None}
        )
        unfinished, ended, started = set(), set(), set()
        for turn in reading.turns:
            if turn.start_wait_s is not None or turn.turn_id in self._started:
                started.add(turn.turn_id)
                if turn.turn_id not in self._started and turn.start_wait_s is not None:
                    self._start_wait.observe(turn.start_wait_s)
            if turn.state not in TERMINAL_STATES or turn.host in new_hosts:
                unfinished.add(turn.turn_id)
                continue
            ended.add(turn.turn_id)
            if turn.turn_id not in self._ended:
                self._finished.labels(turn.state, turn.host or NO_HOST).inc()
        self._unfinished, self._ended, self._started = unfinished, ended, started

    def describe(self) -> list[Metric]:
        """Nothing up front, so registering does not collect."""
        return []

    def collect(self) -> Iterator[Metric]:
        """The gauges: those of a read of the database only while its last one succeeded."""
        yield from PoolGauges(self._source).collect()
        # One reference: a read may finish on the event loop meanwhile.
        reading = self._reading if self._deployment.available else None
        if reading is not None:
            yield from _deployment_gauges(reading)
        if self._background.available:
            yield from queue_gauges(self._queues)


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
    # A gauge whose agreed name ends as a counter's does.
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
    succeeded = GaugeMetricFamily(
        "cloud_agent_host_loop_last_success_timestamp_seconds",
        "When each loop of a Host's processes last succeeded; the loop heartbeat is the Host's "
        "last heartbeat.",
        labels=("host", "loop"),
    )
    for successes in reading.successes:
        succeeded.add_metric((successes.host, "heartbeat"), successes.heartbeat_at)
        for loop, at in successes.loops.items():
            succeeded.add_metric((successes.host, loop), at)
    yield succeeded

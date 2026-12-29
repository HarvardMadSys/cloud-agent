"""Whether this process's background loops do their work, and how often each crashed.

Read from the process's own record, so the values are there during a database outage. A

loop it did not start has no series, rather than one that says it is down.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

if TYPE_CHECKING:
    from collections.abc import Iterator

    from prometheus_client import CollectorRegistry
    from prometheus_client.core import Metric

    from cloud_agent.workers.process_services import BackgroundLoopStates


class BackgroundLoopMetrics:
    """The state of each background loop at the time of the scrape."""

    def __init__(self, loops: BackgroundLoopStates, registry: CollectorRegistry) -> None:
        """Register the metrics of ``loops`` in ``registry``."""
        self._loops = loops
        registry.register(self)

    def describe(self) -> list[Metric]:
        """Nothing up front, so registering does not collect."""
        return []

    def collect(self) -> Iterator[Metric]:
        """One series per loop.

        One that keeps crashing is down between its crashes too, or a scrape that found it up

        would restart the wait of an alert on it.
        """
        up = GaugeMetricFamily(
            "cloud_agent_background_loop_up",
            "1 while a background loop runs; 0 when it stopped or keeps crashing.",
            labels=("loop",),
        )
        restarts = CounterMetricFamily(
            "cloud_agent_background_loop_restarts_total",
            "Times a background loop was started again after a crash.",
            labels=("loop",),
        )
        succeeded = GaugeMetricFamily(
            "cloud_agent_background_loop_last_success_timestamp_seconds",
            "When a pass of a background loop last ended without a failure, or when the loop was "
            "first started if none has.",
            labels=("loop",),
        )
        for loop in self._loops.states():
            up.add_metric((loop.name,), int(loop.working))
            restarts.add_metric((loop.name,), loop.restarts)
            succeeded.add_metric((loop.name,), loop.succeeded_at)
        yield up
        yield restarts
        yield succeeded

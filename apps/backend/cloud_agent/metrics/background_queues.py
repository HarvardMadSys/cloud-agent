"""Gauges of the background queues in the database."""

from __future__ import annotations

from typing import TYPE_CHECKING

from prometheus_client.core import GaugeMetricFamily

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from prometheus_client.core import Metric

    from cloud_agent.domain.metrics import QueueFigures


def queue_gauges(queues: Iterable[QueueFigures]) -> Iterator[Metric]:
    """How many rows of each queue wait, for how long, and how many were given up."""
    waiting = GaugeMetricFamily(
        "cloud_agent_background_queue_waiting",
        "Work in a background queue that nobody has taken up, due now or later.",
        labels=("queue",),
    )
    oldest_due = GaugeMetricFamily(
        "cloud_agent_background_queue_oldest_due_age_seconds",
        "Age of the oldest due work, which can include time when something else held it back; "
        "0 when none is due.",
        labels=("queue",),
    )
    given_up = GaugeMetricFamily(
        "cloud_agent_background_queue_given_up",
        "Work that is not tried again unless a person asks for it.",
        labels=("queue",),
    )
    for figures in queues:
        waiting.add_metric((figures.queue,), figures.waiting)
        oldest_due.add_metric((figures.queue,), figures.oldest_due_age_s)
        given_up.add_metric((figures.queue,), figures.given_up)
    yield waiting
    yield oldest_due
    yield given_up

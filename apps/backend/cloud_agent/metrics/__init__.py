"""Prometheus metrics for the control plane's processes, on a listener of their own.

The application itself gets no route, so neither its listener nor the public edge can
answer a scrape. Only the API process serves the deployment's queue, turn and Host
values: from every process they would be counted several times. No label holds anything a
user supplies: no id, name, repository or raw path.
"""

from __future__ import annotations

from cloud_agent.metrics.listener import METRICS_PORT, install_metrics

__all__ = ["METRICS_PORT", "install_metrics"]

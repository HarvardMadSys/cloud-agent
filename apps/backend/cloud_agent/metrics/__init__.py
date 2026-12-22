"""Prometheus metrics for the control plane's processes, on a listener of their own.

:func:`install_metrics` adds them to an application: it times the
application's requests, and while the application runs it serves ``/metrics``
on a second port. The application itself gets no route, so neither its own
listener nor the public edge in front of it can answer a scrape.

The API process and the MCP, GitHub and model relays each serve their own
requests and database pool under the same names; the scrape job tells them
apart. Only the API process serves the queue, turn and Host values, which are
the deployment's: from every process they would be counted several times. The
background loops reported are the API process's too.

No label holds anything a user supplies: no id, name, repository or raw path.
Labels are route templates, methods, status classes, fixed words, the names of
background loops, and Host names, which administrators choose.
"""

from __future__ import annotations

from cloud_agent.metrics.listener import METRICS_PORT, install_metrics

__all__ = ["METRICS_PORT", "install_metrics"]

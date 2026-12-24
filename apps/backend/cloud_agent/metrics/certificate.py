"""When the certificate this process serves ends, for an alert before it does."""

from __future__ import annotations

from typing import TYPE_CHECKING

from prometheus_client import Gauge

if TYPE_CHECKING:
    from datetime import datetime

    from prometheus_client import CollectorRegistry


def register_certificate_end(end: datetime, registry: CollectorRegistry) -> None:
    """Serve ``end`` as seconds since 1970, which Prometheus's ``time()`` is too."""
    Gauge(
        "cloud_agent_github_relay_certificate_end_timestamp_seconds",
        "When the certificate that the GitHub relay serves ends, in seconds since 1970.",
        registry=registry,
    ).set(end.timestamp())

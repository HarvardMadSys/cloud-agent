"""Port: the read behind the private metrics endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    from cloud_agent.domain.metrics import DeploymentReading, PoolUsage


class MetricsQueries(Protocol):
    """What the metrics endpoint's gauges and turn counts are read from."""

    def pool_usage(self) -> PoolUsage:
        """How much of the connection pool is taken now. Asks the database nothing."""
        ...

    async def read_deployment(
        self, *, since: datetime | None, followed: Collection[str]
    ) -> DeploymentReading:
        """The queue, the Hosts and the turns' progress, from one snapshot.

        Args:
            since: From when created turns and first attempts are reported;
                ``None`` reports unfinished turns alone, with no waits.
            followed: Turns to report whatever became of them. One that no
                longer exists is left out.
        """
        ...

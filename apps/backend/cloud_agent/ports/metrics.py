"""Port: the reads behind the private metrics endpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    from cloud_agent.domain.metrics import DeploymentReading, PoolUsage, QueueFigures


class MetricsQueries(Protocol):
    """What the metrics endpoint's gauges and turn counts are read from."""

    def pool_usage(self) -> PoolUsage:
        """How much of the connection pool is taken now. Asks the database nothing."""
        ...

    async def read_deployment(
        self,
        *,
        since: datetime | None,
        followed: Collection[str],
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> DeploymentReading:
        """The queue, the Hosts and the turns' progress, from one snapshot.

        Args:
            since: From when created turns and first attempts are reported;
                ``None`` reports unfinished turns alone, with no waits.
            followed: Turns to report whatever became of them. One that no
                longer exists is left out.
            max_running_turns_per_user: The deployment's cap on running turns,
                ``0`` for no limit, from ``turns.max_running_per_user``. A turn
                its owner's cap holds back does not wait for a Host: it is not
                in the queue's count or age, and no wait begins before its
                owner was last at the cap.
            running_turn_exceptions: Whether an account may have a cap of its
                own, which replaces the deployment's.
        """
        ...

    async def read_background_queues(
        self, *, max_queued_turns_per_user: int = 0
    ) -> tuple[QueueFigures, ...]:
        """One for each :class:`~cloud_agent.domain.metrics.BackgroundQueue`, an empty one too.

        Args:
            max_queued_turns_per_user: The most turns one user may have queued,
                ``0`` for no limit, from ``turns.max_queued_per_user``. A goal's
                wakeup that this limit holds back waits and is not due.
        """
        ...

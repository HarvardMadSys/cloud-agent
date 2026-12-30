"""Port: reading attempts.

The read half of execution; nothing here writes.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.turn_endings import Tries


class ExecutionQueries(Protocol):
    """Port: reading attempts."""

    async def newest_attempt(self, *, job_id: str) -> dict[str, Any] | None:
        """The job's newest attempt: when it ran and the context it ran in. None before the first."""
        ...

    async def tries_so_far(self, *, attempt_id: int, lease_generation: int) -> Tries | None:
        """What came before a running attempt that could not start its turn.

        ``None`` when the attempt's lease is over.
        """
        ...

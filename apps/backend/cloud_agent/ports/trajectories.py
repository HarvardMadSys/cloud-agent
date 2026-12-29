"""Port: reading what was recorded of the turns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from cloud_agent.domain.trajectory import AttemptTime, AttemptTrajectory
    from cloud_agent_shared.trajectory.facts import Kind


class Trajectories(Protocol):
    """Turns as the spans that were recorded of them."""

    async def times(
        self, job_ids: Sequence[str], *, user_id: str, limit: int
    ) -> dict[str, list[AttemptTime]]:
        """The attempts of each of the user's turns ``job_ids``, oldest first.

        A turn that is not the user's, or that is in a deleted conversation, is left out. Reads up
        to ``limit`` attempts, so an answer with as many can lack some.
        """
        ...

    async def attempt(
        self, *, job_id: str, attempt_id: int, kinds: Collection[Kind], limit: int
    ) -> AttemptTrajectory | None:
        """The attempt with its first ``limit`` spans of ``kinds``, or None if the turn has no such.

        The caller has checked who may read the turn.
        """
        ...

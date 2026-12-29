"""Port: reading what was recorded of the turns."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from cloud_agent.domain.trajectory import Attempt, AttemptTrajectory
    from cloud_agent_shared.trajectory.facts import Kind


class OwnTurn(NamedTuple):
    """An owner's turn with its attempts, oldest first."""

    attempts: list[Attempt]
    model_connection_id: str | None
    #: Of two reads of a turn, the one whose version is greater saw all that the other did.
    version: str


class Trajectories(Protocol):
    """Turns as the spans that were recorded of them.

    A method without ``user_id`` leaves it to the caller to check who may read the turn.
    """

    async def attempts(
        self, job_ids: Sequence[str], *, user_id: str, limit: int
    ) -> dict[str, list[Attempt]]:
        """The attempts of each of the user's turns ``job_ids``, oldest first.

        A turn that is not the user's, or that is in a deleted conversation, is left out. An
        answer with ``limit`` attempts or more can lack some.
        """
        ...

    async def own_turn(self, job_id: str, *, user_id: str) -> OwnTurn | None:
        """The user's turn, or None if it is not theirs or its conversation was deleted."""
        ...

    async def conversation(self, job_id: str, *, user_id: str) -> dict[str, list[Attempt]] | None:
        """The attempts of every turn in the conversation of ``job_id``, or None as above."""
        ...

    async def turn(self, job_id: str) -> list[Attempt]:
        """The attempts of a turn, oldest first."""
        ...

    async def attempt(
        self, *, job_id: str, attempt_id: int, kinds: Collection[Kind], limit: int
    ) -> AttemptTrajectory | None:
        """The attempt with its first ``limit`` spans of ``kinds``, or None if the turn has no such."""
        ...

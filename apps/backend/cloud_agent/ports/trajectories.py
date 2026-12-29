"""Port: reading what was recorded of the turns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from cloud_agent.domain.trajectory import (
        AttemptTime,
        AttemptTrajectory,
        HistoryPage,
        HistoryPlace,
        LogPlace,
        StoredRecord,
        TurnNews,
    )
    from cloud_agent_shared.trajectory.facts import Kind


class Trajectories(Protocol):
    """Turns as the spans that were recorded of them."""

    async def times(
        self, job_ids: Sequence[str], *, user_id: str, limit: int
    ) -> dict[str, list[AttemptTime]]:
        """The attempts of each of the user's turns ``job_ids``, oldest first.

        A turn that is not the user's, or that is in a deleted conversation, is left out. An
        answer with ``limit`` attempts or more can lack some.
        """
        ...

    async def attempt(
        self, *, job_id: str, attempt_id: int, kinds: Collection[Kind], limit: int
    ) -> AttemptTrajectory | None:
        """The attempt with its first ``limit`` spans of ``kinds``, or None if the turn has no such.

        The caller has checked who may read the turn.
        """
        ...

    async def history(
        self,
        *,
        job_id: str,
        user_id: str,
        after: int = 0,
        before: HistoryPlace | None = None,
        limit: int,
    ) -> HistoryPage | None:
        """The newest attempts of the conversation that the user's turn is in, with their spans.

        Processes and requests are left out, and so is the text that an event grew, which is for
        whoever reads its records. A page ends after ``limit`` spans, or with the one that makes it
        large, and so an attempt can be on several, its older spans first.

        :param after: Read only attempts with a higher id.
        :param before: Go on where another page ended.
        :returns: None if the turn is not the user's or its conversation is deleted.
        """
        ...

    async def news(
        self, *, job_id: str, user_id: str, after: LogPlace, limit: int
    ) -> TurnNews | None:
        """What the log of the user's turn gained after ``after``, and how the turn stands.

        Both are of one moment, unless more may follow. Records of what :meth:`history` leaves out
        are left out. None if the turn is not the user's.
        """
        ...

    async def records(
        self, *, job_id: str, attempt_id: int, spans: Sequence[int] | None, after: int, limit: int
    ) -> tuple[list[StoredRecord], bool]:
        """The attempt's log after the record ``after``, whole, and whether more may follow.

        :param spans: Read only the records of these. The caller has checked who may read the turn.
        """
        ...

"""What a node move lets finish on the old server before it stops it."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from cloud_agent.application.compute.compute_clock import now

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.storage.assembly import Storage


class WorkLeft(NamedTuple):
    """The work a stop of the server would cut off."""

    turns: int
    #: Environment runs, sign-ins and Forks. Each ends within half an hour.
    others: int

    def __str__(self) -> str:
        parts = []
        if self.turns:
            parts.append(f"{self.turns} running {'turn' if self.turns == 1 else 'turns'}")
        if self.others == 1:
            parts.append("1 environment run, sign-in or fork")
        elif self.others:
            parts.append(f"{self.others} environment runs, sign-ins or forks")
        return " and ".join(parts)


async def work_left(store: Storage, host: str, *, switch_by: datetime | None) -> WorkLeft:
    """What runs on ``host`` now. From ``switch_by`` on only turns count.

    The rest can be done again, and must not hold up the move until the lease ends.
    """
    turns = await store.compute_resources.running_attempts(host=host)
    if switch_by is not None and now() >= switch_by:
        return WorkLeft(turns, 0)
    return WorkLeft(turns, await store.compute_resources.work_beside_turns(host=host))

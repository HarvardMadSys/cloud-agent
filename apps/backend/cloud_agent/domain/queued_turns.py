"""The limit on how many turns one user may have waiting to start."""

from __future__ import annotations

from cloud_agent.domain.errors import Refused

#: Admin -> Settings -> Operations: queued turns per user, 0 for no limit.
MAX_QUEUED_TURNS_SETTING = "turns.max_queued_per_user"


class QueuedTurnLimitReached(Refused):
    """The owner already has as many ``queued`` turns as the deployment allows.

    Raised inside the transaction that would have written one more, before that
    turn is written. An owner's own request answers it as the refusal it is.
    Work that nobody is waiting on, a waiting message or a goal's next round,
    waits for a turn to start instead.
    """

    def __init__(self, limit: int) -> None:
        """Say what the limit is and what makes room."""
        turns = "turn" if limit == 1 else "turns"
        super().__init__(
            "limited",
            "queued_turn_limit",
            f"You already have {limit} {turns} waiting to start, which is the limit. "
            "Try again after one starts, or stop one that is waiting.",
        )
        self.limit = limit


__all__ = ["MAX_QUEUED_TURNS_SETTING", "QueuedTurnLimitReached"]

"""The refusals of a sandbox reservation that will pass, each with its answer to the host.

The store raises them out of the reservation's transaction, which has then written nothing.
"""

from __future__ import annotations

from cloud_agent.domain.errors import Refused


class ReservationDeferred(Refused):
    """A claimed turn cannot reserve its sandbox now, for a reason that will pass.

    The turn goes back to the queue with no attempt spent. That is safe only because a claim
    refuses the same state, so the turn is not handed out again before the state has passed. A
    refusal that no claim checks must not be one of these: its turn would return for ever.
    """


class HostNotOnline(ReservationDeferred):
    """The host left the pool after it claimed a new chat's first turn: it drains, say."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "host_not_online",
            "This host takes no new chats now; the turn was returned to the queue.",
        )


class ReservationForkInProgress(ReservationDeferred):
    """A Fork of the chat started after its turn was claimed.

    The Fork is copying the chat's settled session, so no turn may be added to it.
    """

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "fork_in_progress",
            "This chat is being forked; the turn was returned to the queue.",
        )

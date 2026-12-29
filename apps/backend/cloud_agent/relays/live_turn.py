"""The running turn a sandbox speaks for, read for each request and again after a wait.

A placeholder outlives its turns, so every request asks the database which turn its residency is
serving now. What a turn is told apart by differs between the relays, and so does what they answer
when there is none.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.relays.placeholder import Residency

    #: A repository's lookup of the turn that a residency is serving.
    type Lookup = Callable[..., Awaitable[dict[str, Any] | None]]

#: A request goes on by what its turn was when it came in, unless it has taken longer than this:
#: then the turn is read again first.
TURN_FRESH_S = 1.0


class NoRunningTurn(Exception):
    """The residency is serving no running turn, so its placeholder is refused for now."""


async def running_turn(lookup: Lookup, residency: Residency) -> dict[str, Any]:
    """The turn that ``residency`` is serving; raises :class:`NoRunningTurn` between turns."""
    turn = await lookup(**residency._asdict())
    if turn is None:
        raise NoRunningTurn
    return turn


async def turn_after_wait(
    lookup: Lookup, residency: Residency, *, since: float
) -> dict[str, Any] | None:
    """The turn as it is now, if the request has waited since ``since``, or ``None`` if it has not.

    ``since`` is by the monotonic clock. The caller compares the turn with the one it admitted: a
    request never goes on for another. Raises :class:`NoRunningTurn` when there is none any more.
    """
    if time.monotonic() - since < TURN_FRESH_S:
        return None
    return await running_turn(lookup, residency)


def log_for(turn: dict[str, Any]) -> None:
    """Have every later log line of this request name ``turn``."""
    log_context.add(
        job_id=turn.get("job_id"),
        attempt_id=turn.get("attempt_id"),
        thread_id=turn.get("thread_id"),
    )

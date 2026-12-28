"""Ending residencies whose right to run is gone, without cutting an admitted turn off.

A residency that serves no admitted turn is released at once. One that does is marked instead:
its turn is stopped as by its owner's Stop, so that the agent can end it at its own boundary
and the chat keeps its context. The mark, ``residency_ends_at``, says when the residency
``residency_ends_generation`` is released if the turn has not ended by then.
``release_due_residencies`` releases a marked one as soon as its turn has ended, or at that time.
The mark stays until the host was asked to close the process, or the member's next process gets a
residency of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import CANCELLED, FAILED
from cloud_agent.ports.residency import EndedResidencies
from cloud_agent.storage._sql.sandbox_transitions import (
    MARK_MEMBERS_SQL,
    MARK_STALE_MEMBERS_SQL,
    RELEASE_DUE_MEMBERS_SQL,
    RELEASE_MEMBERS_SQL,
    RELEASE_STALE_MEMBERS_SQL,
)
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED

if TYPE_CHECKING:
    from collections.abc import Sequence

#: How long a stopped turn may take to settle before its residency is released under it, which
#: ends its chat. An agent answers the interrupt within a second or so.
STOPPED_TURN_LIMIT_S = 30.0

#: Why a turn was stopped, for its owner to read.
CONNECTION_CHANGED = (
    "This response was stopped because its model connection was changed, turned off or deleted."
)
ACCESS_ENDED = "This response was stopped because Agent access ended for this account."

#: What a stopped turn's reason goes on with when its chat was lost all the same.
_CHAT_LOST = "The agent did not end its turn properly, so this chat cannot go on. Start a new task."

#: The reason a stopped turn ends with, before the text of whoever ends it: its host knows only
#: that it was stopped, and names the owner.
STOP_REASON_FIRST = "COALESCE(j.stop_reason, {detail}, j.detail)"

#: Whether the turn of job ``j`` was cut short: its ``stop_reason`` says so whoever ends it.
_INTERRUPTED = f"COALESCE(POSITION('{RUN_INTERRUPTED}' IN j.stop_reason), 0) > 0"


def ended_detail(state: str, detail: str) -> str:
    """The detail a turn ends with, of the SQL ``state`` it ends in and the ``detail`` given."""
    return (
        f"CASE WHEN {state} = '{CANCELLED}' OR {_INTERRUPTED} "
        f"THEN {STOP_REASON_FIRST.format(detail=detail)} ELSE COALESCE({detail}, j.detail) END"
    )


async def end_residencies(conn: Any, thread_ids: Sequence[str]) -> EndedResidencies:
    """End these chats' residencies; the caller stops their turns and holds their memberships."""
    return await _end(conn, thread_ids, MARK_MEMBERS_SQL, RELEASE_MEMBERS_SQL, None)


async def end_stale_residencies(
    conn: Any, thread_ids: Sequence[str], connection_id: str | None
) -> EndedResidencies:
    """End those of the chats' residencies that run on an older state of a connection.

    The caller holds the memberships, and stops the turns returned.
    """
    return await _end(
        conn, thread_ids, MARK_STALE_MEMBERS_SQL, RELEASE_STALE_MEMBERS_SQL, connection_id
    )


async def _end(
    conn: Any, thread_ids: Sequence[str], mark: str, release: str, connection_id: str | None
) -> EndedResidencies:
    threads = list(thread_ids)
    stopping = await conn.fetch(mark, threads, connection_id, STOPPED_TURN_LIMIT_S)
    released = await conn.fetch(release, threads, connection_id)
    return EndedResidencies([dict(row) for row in released], [dict(row) for row in stopping])


async def say_chat_lost(conn: Any, job_id: str) -> None:
    """Tell the owner of a turn the platform stopped that its chat is lost too."""
    await conn.execute(
        "UPDATE agent_jobs SET detail = stop_reason || ' ' || $2, updated_at = NOW() "
        "WHERE id = $1 AND stop_reason IS NOT NULL AND state = ANY($3::text[])",
        job_id,
        _CHAT_LOST,
        [CANCELLED, FAILED],
    )


async def release_due_residencies(conn: Any, thread_id: str | None = None) -> None:
    """Release the marked residencies whose turn has ended, or whose time is over."""
    await conn.execute(RELEASE_DUE_MEMBERS_SQL, thread_id)

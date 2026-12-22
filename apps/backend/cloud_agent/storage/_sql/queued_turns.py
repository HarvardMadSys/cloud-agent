"""Holding an owner to the limit on queued turns.

Every statement that inserts a ``queued`` turn runs :func:`require_queue_room`
first, in its own transaction. A Fork does not: it copies ended turns, and
writes one that has not ended as ``cancelled``
(:mod:`cloud_agent.storage.repositories.session_fork`). Nor does a turn that
goes back to ``queued`` when its host is lost: it was admitted once.
"""

from __future__ import annotations

from typing import Any

from cloud_agent.domain.queued_turns import QueuedTurnLimitReached

# Reads at most ``limit`` rows, however many the owner has.
_AT_LIMIT_SQL = """
SELECT count(*) >= $2::bigint FROM (
    SELECT 1 FROM agent_jobs WHERE user_id = $1 AND state = 'queued' LIMIT $2::bigint
) queued
"""


async def queued_turn_limit_reached(conn: Any, *, user_id: str, limit: int) -> bool:
    """Whether the owner has ``limit`` queued turns now; always False for 0.

    Takes no lock, so the answer may be stale at once: it saves work that the
    insert would refuse, and :func:`require_queue_room` decides.
    """
    return limit > 0 and bool(await conn.fetchval(_AT_LIMIT_SQL, user_id, limit))


async def require_queue_room(conn: Any, *, user_id: str, limit: int) -> None:
    """Raise :class:`QueuedTurnLimitReached` unless the owner may queue one more turn.

    Call it immediately before the insert, with every other row the transaction
    needs already locked: the owner's advisory lock is the last in the lock
    order (:mod:`cloud_agent.storage`). It is held to the end of the
    transaction, so a second submission counts the turn this one writes. The
    count is a statement of its own, and so sees what committed while the lock
    was waited for. With a limit of 0 this runs no statement.
    """
    if limit <= 0:
        return
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended('agent-queued-turns:' || $1, 0))", user_id
    )
    if await queued_turn_limit_reached(conn, user_id=user_id, limit=limit):
        raise QueuedTurnLimitReached(limit)

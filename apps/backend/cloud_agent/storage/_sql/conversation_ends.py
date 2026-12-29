"""Archiving and deleting conversations, whoever asks: their owner's selection or a project's end."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.conversation_refusals import SelectedSessionForking
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_ARCHIVED
from cloud_agent.storage._sql.goals import CANCEL_QUEUED_GOAL_ROUNDS_SQL, PAUSE_GOALS_SQL
from cloud_agent.storage._sql.jobs import SESSION_FORKING_SQL
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.residency_ends import end_residencies
from cloud_agent.storage._sql.sandbox import lock_memberships

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.domain.residency import EndedResidencies


async def lock_with_side_chats(
    conn: asyncpg.Connection, thread_ids: list[str], user_id: str
) -> list[str] | None:
    """Lock the owner's selected conversations and their side chats, in id order.

    Returns the selection followed by the side chats it did not name, or ``None`` when a
    selected conversation is not the owner's or is deleted.

    A Fork holds its source while it inserts a side chat, and the statement that waited for
    that source returns only rows its own snapshot had. So the side chats are read again under
    the locks, and when one is missing everything is given back to a savepoint and locked again
    in one statement, which keeps id order. ``FOR NO KEY UPDATE``, because the Fork's foreign
    key check must not wait for a main conversation held here.
    """
    while True:
        savepoint = conn.transaction()
        await savepoint.start()
        rows = await conn.fetch(
            "SELECT id FROM agent_threads "
            "WHERE user_id = $2 AND deleted_at IS NULL "
            "AND (id = ANY($1::text[]) OR side_chat_of = ANY($1::text[])) "
            "ORDER BY id FOR NO KEY UPDATE",
            thread_ids,
            user_id,
        )
        locked = {str(row["id"]) for row in rows}
        if not locked.issuperset(thread_ids):
            await savepoint.commit()
            return None
        current = await conn.fetch(
            "SELECT id FROM agent_threads "
            "WHERE user_id = $2 AND deleted_at IS NULL "
            "AND side_chat_of = ANY($1::text[])",
            thread_ids,
            user_id,
        )
        if locked.issuperset(str(row["id"]) for row in current):
            await savepoint.commit()
            selected = set(thread_ids)
            return [*thread_ids, *(str(row["id"]) for row in rows if row["id"] not in selected)]
        await savepoint.rollback()


async def set_archived(
    conn: asyncpg.Connection, thread_ids: list[str], user_id: str, *, archived: bool
) -> dict[str, dict[str, Any]]:
    """Archive or restore locked conversations; each one's new state by id.

    Automatic rounds do not belong in an archived conversation: its goal is paused for the
    owner to resume. Waiting messages stay waiting, and stay stopped after a restore.
    """
    updated = await conn.fetch(
        """
        UPDATE agent_threads
        SET archived_at = CASE WHEN $3 THEN COALESCE(archived_at, NOW()) ELSE NULL END
        WHERE id = ANY($1::text[]) AND user_id = $2
        RETURNING id AS thread_id, archived_at
        """,
        thread_ids,
        user_id,
        archived,
    )
    if archived:
        await conn.execute(
            PAUSE_GOALS_SQL,
            thread_ids,
            "archived",
            "the conversation was archived; resume the goal to continue it",
        )
        await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, thread_ids)
        await conn.execute(PAUSE_QUEUE_SQL, thread_ids, QUEUE_PAUSED_ARCHIVED)
    return {str(row["thread_id"]): dict(row) for row in updated}


async def delete_conversations(
    conn: asyncpg.Connection, thread_ids: list[str], user_id: str
) -> EndedResidencies:
    """Delete locked conversations, stop their turns and remove what the owner sent them.

    Raises:
        SelectedSessionForking: One of them is the source or the target of an unfinished Fork.
    """
    if await conn.fetchval(
        f"""
        SELECT EXISTS (
            SELECT 1 FROM unnest($1::text[]) AS t(session_id) WHERE {SESSION_FORKING_SQL}
        )
        """,
        thread_ids,
    ):
        raise SelectedSessionForking
    await conn.execute(
        "UPDATE agent_threads SET deleted_at = NOW() WHERE id = ANY($1::text[]) AND user_id = $2",
        thread_ids,
        user_id,
    )
    # Claims read the tombstone only for an automatic round, so any other queued turn
    # is cancelled here. A running one stops through its worker's fenced transition.
    await conn.execute(
        "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE, "
        "terminal_resume_pending = TRUE, updated_at = NOW() "
        "WHERE thread_id = ANY($1::text[]) AND state = 'queued'",
        thread_ids,
    )
    await conn.execute(
        "UPDATE agent_jobs SET cancel_requested = TRUE, updated_at = NOW() "
        "WHERE thread_id = ANY($1::text[]) AND state = 'running'",
        thread_ids,
    )
    await conn.execute(PAUSE_GOALS_SQL, thread_ids, "cancelled", "the conversation was deleted")
    # Memberships in thread order first, as a heartbeat extending several takes them:
    # the update's plan picks its own order.
    await lock_memberships(conn, thread_ids)
    ended = await end_residencies(conn, thread_ids)
    # The owner's content, not an audit row like the job rows the soft delete keeps,
    # and the foreign key's cascade never fires while those survive.
    await conn.execute(
        "DELETE FROM agent_job_attachments WHERE thread_id = ANY($1::text[]) AND user_id = $2",
        thread_ids,
        user_id,
    )
    # So are messages never sent, and the uploads they hold, staged without a thread.
    await conn.execute(
        """
        DELETE FROM agent_job_attachments
        WHERE user_id = $2 AND pending_message_id IN (
            SELECT id FROM agent_pending_messages WHERE thread_id = ANY($1::text[])
        )
        """,
        thread_ids,
        user_id,
    )
    await conn.execute(
        "DELETE FROM agent_pending_messages WHERE thread_id = ANY($1::text[])",
        thread_ids,
    )
    # And the keys of those taken or deleted before: each has a hash of the message's text.
    await conn.execute(
        "DELETE FROM agent_spent_message_keys WHERE thread_id = ANY($1::text[])",
        thread_ids,
    )
    return ended

"""The messages of a conversation's transcript that a running turn adds, in the caller's transaction."""

from __future__ import annotations

from typing import Any, NamedTuple

from cloud_agent.storage._sql.pending_messages import remove_pending_message

#: Names the one row whose owner the writing transaction wakes itself, after
#: its commit, as ``<kind>:<id>``: ``agent_notify_owner_change`` then leaves
#: that row's notification out of the transaction. It is
#: set with ``is_local``, so it ends with the transaction.
OWNER_WAKE_AFTER_COMMIT = "cloud_agent.owner_wake_after_commit"

#: Bumps the conversation of job ``$1``, having first named it in
#: :data:`OWNER_WAKE_AFTER_COMMIT`. ``MATERIALIZED``: the setting is made before
#: the update, and so before the update's triggers run.
_BUMP_CONVERSATION_SQL = f"""
    WITH conversation AS MATERIALIZED (
        SELECT thread_id,
               set_config('{OWNER_WAKE_AFTER_COMMIT}', 'thread:' || thread_id, true)
        FROM agent_jobs
        WHERE id = $1 AND thread_id IS NOT NULL
    )
    UPDATE agent_threads t
    SET updated_at = NOW()
    FROM conversation
    WHERE t.id = conversation.thread_id
"""


class Source(NamedTuple):
    """What a message is a copy of: a span of an attempt, or an event of an older host."""

    attempt_id: int | None = None
    span: int | None = None
    event_id: int | None = None


async def add_answer(conn: Any, *, job_id: str, text: str, truncated: bool, source: Source) -> None:
    """Add an answer of the main agent.

    It moves its conversation's ``updated_at``. The caller wakes the owner's tabs for it once its
    transaction has committed, and the conversation's trigger sends nothing from inside: a
    transaction that notifies takes Postgres's notify lock at commit.
    """
    # The conversation is bumped first: the message row's foreign key locks its job, and holding a
    # job while waiting for its conversation deadlocks with a cancel.
    await conn.execute(_BUMP_CONVERSATION_SQL, job_id)
    await conn.execute(
        """
        INSERT INTO agent_thread_messages
            (thread_id, job_id, role, content, truncated,
             source_attempt_id, source_span, source_event_id)
        SELECT thread_id, id, 'assistant', $2, $3, $4, $5, $6
        FROM agent_jobs
        WHERE id = $1 AND thread_id IS NOT NULL
        ON CONFLICT DO NOTHING
        """,
        job_id,
        text,
        truncated,
        *source,
    )


async def take_message_sent_into_turn(
    conn: Any, *, job_id: str, text: str, message_id: Any, source: Source
) -> None:
    """Move a message the owner sent into this turn from the queue to the transcript.

    The queue lets go of it whatever state it is in: the model has it now, and
    sending it again would repeat it. The text is the queue's own copy while it
    still has the message. The thread is locked before the queue row, the order
    a settlement takes them in.
    """
    thread_id = await conn.fetchval("SELECT thread_id FROM agent_jobs WHERE id = $1", job_id)
    if thread_id is None:
        return
    await conn.execute("SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id)
    waiting = None
    if isinstance(message_id, str) and message_id:
        waiting = await conn.fetchrow(
            "SELECT prompt FROM agent_pending_messages WHERE id = $1 AND thread_id = $2 FOR UPDATE",
            message_id,
            thread_id,
        )
    said = str(waiting["prompt"]) if waiting is not None else text
    if not said.strip():
        return
    await conn.execute(
        """
        INSERT INTO agent_thread_messages
            (thread_id, job_id, role, content, mid_turn,
             source_attempt_id, source_span, source_event_id)
        VALUES ($1, $2, 'user', $3, TRUE, $4, $5, $6)
        ON CONFLICT DO NOTHING
        """,
        thread_id,
        job_id,
        said,
        *source,
    )
    if waiting is not None:
        await remove_pending_message(
            conn, thread_id=thread_id, message_id=str(message_id), taken_by=job_id
        )
    await conn.execute("UPDATE agent_threads SET updated_at = NOW() WHERE id = $1", thread_id)

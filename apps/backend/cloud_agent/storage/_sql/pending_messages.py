"""Pending-message rows, and the statements every writer of a thread's queue shares."""

from __future__ import annotations

from typing import Any

from cloud_agent.domain.conversation_refusals import ClientRequestConflict
from cloud_agent.storage._sql.rows import load_json

#: A pending message as every reader sees it.
PENDING_MESSAGE_COLUMNS = (
    "id, thread_id, user_id, position, state, revision, prompt, skill_ids, "
    "attachment_ids, model, model_connection_id, reasoning_effort, client_request_id, "
    "client_request_fingerprint, send_now_job_id, send_now_requested_at, "
    "last_error, created_at, updated_at"
)

#: A turn that has not ended. Anything that is not terminal counts, so a state
#: added later is waited for rather than raced.
LIVE_TURN_SQL = "state NOT IN ('succeeded', 'failed', 'cancelled')"

#: Stop a queue from moving by itself, if it holds anything, and say why.
#:
#: ``COALESCE`` keeps the first reason, which only the owner's continue clears. A
#: thread with an empty queue is left alone: a reason on it would make the next
#: message the owner sends wait for no visible cause.
PAUSE_QUEUE_SQL = """
UPDATE agent_threads t
SET queue_paused_reason = COALESCE(t.queue_paused_reason, $2)
WHERE t.id = ANY($1::text[])
  AND EXISTS (SELECT 1 FROM agent_pending_messages p WHERE p.thread_id = t.id)
"""

#: The messages sent into a turn that goes back to the queue, whose next attempt needs them.
#:
#: One the agent took is gone from the table, and a host keeps what it holds for the attempt it
#: was sent to, so none is given twice. The new revision keeps a late answer for that attempt from
#: counting. ``updated_at`` as ``begin_send_now`` leaves it lets the next recovery pass take the
#: message at once.
HAND_OVER_AGAIN_SQL = """
UPDATE agent_pending_messages
SET send_now_handed_off = FALSE, revision = revision + 1, updated_at = send_now_requested_at
WHERE send_now_job_id = $1 AND state = 'sending'
"""


async def remove_pending_message(
    conn: Any, *, thread_id: str, message_id: str, taken_by: str | None = None
) -> None:
    """Take a message out of its thread's queue; the caller holds the thread's row lock.

    Its sender's key is kept, with the turn that took it (``taken_by``), or a send repeated after
    a lost answer would make the message again. The last message takes the pause with it, or the
    next one would wait for no visible cause.
    """
    await conn.execute(
        """
        INSERT INTO agent_spent_message_keys
            (user_id, client_request_id, client_request_fingerprint, thread_id, job_id)
        SELECT user_id, client_request_id, client_request_fingerprint, thread_id, $2
        FROM agent_pending_messages WHERE id = $1 AND client_request_id IS NOT NULL
        ON CONFLICT (user_id, client_request_id) DO NOTHING
        """,
        message_id,
        taken_by,
    )
    await conn.execute("DELETE FROM agent_pending_messages WHERE id = $1", message_id)
    await conn.execute(
        "UPDATE agent_threads t SET queue_paused_reason = NULL "
        "WHERE t.id = $1 AND t.queue_paused_reason IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM agent_pending_messages p WHERE p.thread_id = t.id)",
        thread_id,
    )


def pending_message_row(
    row: Any, attachments: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """One pending message as a plain dict, with its JSON columns decoded."""
    message = dict(row)
    message["skill_ids"] = load_json(message["skill_ids"])
    message["attachment_ids"] = load_json(message["attachment_ids"])
    message["attachments"] = list(attachments or [])
    return message


async def pending_attachments(conn: Any, message_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    """The uploads each message holds, without their bytes, in upload order."""
    if not message_ids:
        return {}
    rows = await conn.fetch(
        """
        SELECT pending_message_id, id, path, content_type,
               octet_length(content) AS size_bytes
        FROM agent_job_attachments
        WHERE pending_message_id = ANY($1::text[])
        ORDER BY id
        """,
        message_ids,
    )
    held: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        held.setdefault(str(row["pending_message_id"]), []).append(
            {
                "id": row["id"],
                "path": row["path"],
                "content_type": row["content_type"],
                "size_bytes": row["size_bytes"],
            }
        )
    return held


async def list_pending_messages(conn: Any, thread_id: str) -> list[dict[str, Any]]:
    """A thread's pending messages in the order they will be sent."""
    rows = await conn.fetch(
        f"SELECT {PENDING_MESSAGE_COLUMNS} FROM agent_pending_messages "
        "WHERE thread_id = $1 ORDER BY position",
        thread_id,
    )
    held = await pending_attachments(conn, [str(row["id"]) for row in rows])
    return [pending_message_row(row, held.get(str(row["id"]))) for row in rows]


async def read_pending_message(conn: Any, message_id: str) -> dict[str, Any] | None:
    """One pending message with its uploads, or ``None`` once it is gone."""
    row = await conn.fetchrow(
        f"SELECT {PENDING_MESSAGE_COLUMNS} FROM agent_pending_messages WHERE id = $1",
        message_id,
    )
    if row is None:
        return None
    held = await pending_attachments(conn, [message_id])
    return pending_message_row(row, held.get(message_id))


async def message_made_by_key(
    conn: Any, *, user_id: str, client_request_id: str, fingerprint: str | None
) -> dict[str, Any] | None:
    """The message an owner's key made, while it waits, or the turn that took it while running.

    ``None`` for one that became a turn of its own, which carries the key. Raises
    ``ClientRequestConflict`` if the key named another submission, or a message its owner has
    deleted since: it is not made again.
    """
    # The message first: it leaves in the commit that keeps its key.
    row = await conn.fetchrow(
        "SELECT id, client_request_fingerprint FROM agent_pending_messages "
        "WHERE user_id = $1 AND client_request_id = $2",
        user_id,
        client_request_id,
    )
    if row is not None:
        if row["client_request_fingerprint"] != fingerprint:
            raise ClientRequestConflict
        message = await read_pending_message(conn, str(row["id"]))
        if message is not None:
            return {"message": message}
    spent = await conn.fetchrow(
        "SELECT job_id, client_request_fingerprint FROM agent_spent_message_keys "
        "WHERE user_id = $1 AND client_request_id = $2",
        user_id,
        client_request_id,
    )
    if spent is None:
        return None
    if spent["job_id"] is None or spent["client_request_fingerprint"] != fingerprint:
        raise ClientRequestConflict
    return {"job_id": str(spent["job_id"])}

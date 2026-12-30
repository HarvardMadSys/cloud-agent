"""The messages an owner has written but the platform has not sent yet.

Every write of an owner is scoped to them, and every change to a message is conditional on the
revision the caller read, so two tabs produce one winner and a loser that can see what won.

A write takes the thread's row lock first, as appending a turn, forking, cancelling and archiving
do, so the queue, the turns it becomes and the thread's pause reason change in one order. A
second settlement therefore waits for the first, then sees the turn it created and does nothing.
A send-now answer locks the attempt it speaks for before the thread.
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg

from cloud_agent.domain.attachments import AttachmentError
from cloud_agent.domain.conversation_refusals import (
    AttachmentsUnavailable,
    ClientRequestConflict,
    ConversationChanged,
    ConversationNotFound,
    PendingMessageChanged,
    PendingMessageHandedOver,
    PendingMessageHeld,
    PendingMessageNotFound,
    SandboxContextLost,
    SendNowHasAttachments,
    SendNowModelMismatch,
    SendNowNotRunning,
    SendNowSkillMismatch,
    SessionArchived,
    TurnAlreadyWaiting,
)
from cloud_agent.domain.execution import RUNNING
from cloud_agent.domain.ids import new_pending_message_id
from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.domain.pending_messages import (
    HAND_OVER_LEASE_S,
    MAX_PENDING_ERROR_CHARS,
    PENDING_HELD,
    PENDING_QUEUED,
    PENDING_SENDING,
    QUEUE_PAUSED_FAILED,
    QUEUE_PAUSED_STOPPED,
    PreparedHead,
    SettleOutcome,
)
from cloud_agent.domain.queued_turns import QueuedTurnLimitReached
from cloud_agent.domain.requests import check_client_request
from cloud_agent.storage._sql.goals import end_wait_for_message
from cloud_agent.storage._sql.pending_messages import (
    LIVE_TURN_SQL,
    PAUSE_QUEUE_SQL,
    PENDING_MESSAGE_COLUMNS,
    list_pending_messages,
    message_made_by_key,
    pending_message_row,
    read_pending_message,
    remove_pending_message,
)
from cloud_agent.storage._sql.queue_figures import queue_figures_sql
from cloud_agent.storage._sql.queued_turns import queued_turn_limit_reached
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage.repositories.conversation_commands import insert_follow_up

_CLIENT_REQUEST_CONSTRAINT = "uq_agent_pending_messages_client_request"

#: How the newest turn's ending stops a queue that has messages waiting.
_PAUSE_FOR_ENDING = {"failed": QUEUE_PAUSED_FAILED, "cancelled": QUEUE_PAUSED_STOPPED}

_SEND_NOW_TARGET_ENDED = (
    "The target turn ended before it was known whether it took the message sent now."
)


async def _lock_owned_thread(conn: Any, *, thread_id: str, user_id: str) -> Any:
    """The owner's live thread, locked, or ``None`` when it is not theirs."""
    return await conn.fetchrow(
        "SELECT id, archived_at, queue_paused_reason, queue_settled_job_id "
        "FROM agent_threads WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL "
        "FOR NO KEY UPDATE",
        thread_id,
        user_id,
    )


async def _current_message(conn: Any, message_id: str) -> dict[str, Any]:
    """The message as it is now, for a refusal; the caller holds its row's lock."""
    message = await read_pending_message(conn, message_id)
    assert message is not None
    return message


async def _continue_if_idle(conn: Any, *, thread_id: str) -> bool:
    """Record the owner continuing a conversation; whether nothing is running in it.

    Clears the pause and marks the newest turn's ending as seen, or a settlement looking at it
    afresh would pause the queue straight back. With a turn still running, nothing is recorded.
    One the owner has stopped does not count as running: they continue past its ending too.
    """
    live = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM agent_jobs "
        f"WHERE thread_id = $1 AND {LIVE_TURN_SQL} AND NOT cancel_requested)",
        thread_id,
    )
    if live:
        return False
    latest = await conn.fetchval(
        "SELECT id FROM agent_jobs WHERE thread_id = $1 ORDER BY turn_no DESC LIMIT 1",
        thread_id,
    )
    await conn.execute(
        "UPDATE agent_threads SET queue_paused_reason = NULL, queue_settled_job_id = $2 "
        "WHERE id = $1",
        thread_id,
        latest,
    )
    return True


async def _require_room_for_next_turn(
    conn: Any, *, thread_id: str, user_id: str, limit: int
) -> None:
    """Refuse a message that would be the next turn now while its owner is at the limit.

    Only when no turn is live and nothing waits before it, since the settlement after it then
    makes it a turn at once. A limit reached in between leaves the message waiting.
    """
    if limit <= 0:
        return
    behind = await conn.fetchval(
        f"SELECT EXISTS (SELECT 1 FROM agent_jobs WHERE thread_id = $1 AND {LIVE_TURN_SQL}) "
        "OR EXISTS (SELECT 1 FROM agent_pending_messages WHERE thread_id = $1)",
        thread_id,
    )
    if not behind and await queued_turn_limit_reached(conn, user_id=user_id, limit=limit):
        raise QueuedTurnLimitReached(limit)


async def _replayed_on(
    conn: Any, *, user_id: str, client_request_id: str, fingerprint: str | None
) -> dict[str, Any] | None:
    """What an owner's key already made: a turn first, then a message.

    A sent message carried its key onto its turn and was deleted here, so in this order, under
    the thread's lock that promotion takes, the key is never missed between the two reads.
    """
    job = await conn.fetchrow(
        "SELECT id, client_request_fingerprint FROM agent_jobs "
        "WHERE user_id = $1 AND client_request_id = $2",
        user_id,
        client_request_id,
    )
    if job is not None:
        if job["client_request_fingerprint"] != fingerprint:
            raise ClientRequestConflict
        return {"job_id": str(job["id"])}
    return await message_made_by_key(
        conn, user_id=user_id, client_request_id=client_request_id, fingerprint=fingerprint
    )


async def _pin_attachments(
    conn: Any, *, message_id: str, user_id: str, attachment_ids: list[int] | None
) -> None:
    """Pin the named uploads to this message, and release any it no longer names.

    Only a staged upload of the same owner that no other message holds can be pinned; anything
    else rolls the write back.
    """
    ids = sorted({int(value) for value in attachment_ids or []})
    await conn.execute(
        "UPDATE agent_job_attachments SET pending_message_id = NULL "
        "WHERE pending_message_id = $1 AND NOT (id = ANY($2::bigint[]))",
        message_id,
        ids,
    )
    if not ids:
        return
    pinned = await conn.fetchval(
        """
        WITH pinned AS (
            UPDATE agent_job_attachments SET pending_message_id = $1
            WHERE user_id = $2 AND job_id IS NULL AND id = ANY($3::bigint[])
              AND (pending_message_id IS NULL OR pending_message_id = $1)
            RETURNING id
        )
        SELECT count(*) FROM pinned
        """,
        message_id,
        user_id,
        ids,
    )
    if int(pinned or 0) != len(ids):
        raise AttachmentsUnavailable


def _json_or_null(value: list[int] | None) -> str | None:
    """A JSON array column's text, or NULL — this pool registers no JSONB codec."""
    return None if value is None else json.dumps(value)


def _steerable_into(message: Any, live: Any) -> bool:
    """Whether ``message`` may go into ``live``'s running turn.

    One that names no model fits any turn. Another fits only a turn on that model from the same
    source: two connections offering one id are billed to different accounts.
    """
    if not message["model"]:
        return True
    return message["model"] == live["model"] and (message["model_connection_id"] or None) == (
        live["model_connection_id"] or None
    )


async def _same_skills(conn: asyncpg.Connection, message: Any, live: Any) -> bool:
    """Whether ``message`` names no skills of its own, or those ``live`` runs with.

    One that its owner has deleted since cannot be named, so a message without it chose no other.
    """
    chosen = load_json(message["skill_ids"])
    if chosen is None:
        return True
    running = {skill["id"] for skill in load_json(live["skills"]) or []}
    if not running.issuperset(chosen):
        return False
    return not await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM agent_skills "
        "WHERE id = ANY($1::bigint[]) AND deleted_at IS NULL)",
        list(running.difference(chosen)),
    )


async def _submit_idle_only(
    conn: asyncpg.Connection,
    *,
    thread_id: str,
    user_id: str,
    expected_latest_job_id: str | None,
    prompt: str,
    model: str | None,
    model_connection_id: str | None,
    reasoning_effort: str | None,
    reset_reasoning_effort: bool,
    skills: list[dict[str, Any]] | None,
    attachments: list[dict[str, Any]] | None,
    client_request_id: str | None,
    client_request_fingerprint: str | None,
    max_queued_turns_per_user: int,
) -> dict[str, Any]:
    """Create an idle-only submission's turn, inside the caller's transaction.

    The caller holds the owner's thread lock. A refusal is raised, so the
    transaction rolls back.
    """
    # The thread lock freezes the newest turn. Its job is locked only under the group, once
    # that shows nothing in flight (see the lock order in storage).
    latest_job_id = await conn.fetchval(
        "SELECT id FROM agent_jobs WHERE thread_id = $1 ORDER BY turn_no DESC LIMIT 1",
        thread_id,
    )
    if expected_latest_job_id is None or latest_job_id != expected_latest_job_id:
        raise ConversationChanged
    # Own membership before group, as member reservation, follow-ups and Fork do. Never lock
    # sibling members after the group: they may hold their row while waiting for it.
    membership = await conn.fetchrow(
        "SELECT sandbox_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1 FOR UPDATE",
        thread_id,
    )
    if membership is None:
        raise ConversationChanged
    group = await conn.fetchrow(
        "SELECT id, active_operation_count FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
        membership["sandbox_id"],
    )
    if group is None:
        raise ConversationChanged
    current = await conn.fetchrow(
        f"""
        SELECT
            EXISTS (SELECT 1 FROM agent_jobs job
                    JOIN agent_thread_sandbox_memberships member
                      ON member.thread_id = job.thread_id
                    WHERE member.sandbox_id = $1
                      AND job.{LIVE_TURN_SQL}) AS has_live_turn,
            EXISTS (SELECT 1 FROM agent_pending_messages message
                    JOIN agent_thread_sandbox_memberships member
                      ON member.thread_id = message.thread_id
                    WHERE member.sandbox_id = $1) AS has_pending_message,
            EXISTS (SELECT 1 FROM agent_thread_sandbox_memberships member
                    WHERE member.sandbox_id = $1
                      AND (member.active_attempt_id IS NOT NULL
                           OR member.fork_operation_id IS NOT NULL))
                AS has_active_member
        """,
        group["id"],
    )
    if (
        current["has_live_turn"]
        or current["has_pending_message"]
        or current["has_active_member"]
        or group["active_operation_count"] != 0
    ):
        raise ConversationChanged
    job = await insert_follow_up(
        conn,
        parent_job_id=expected_latest_job_id,
        user_id=user_id,
        prompt=prompt,
        model=model,
        model_connection_id=model_connection_id,
        reasoning_effort=reasoning_effort,
        reset_reasoning_effort=reset_reasoning_effort,
        skills=skills,
        attachments=attachments,
        yield_to_queued=True,
        client_request_id=client_request_id,
        client_request_fingerprint=client_request_fingerprint,
        max_queued_turns_per_user=max_queued_turns_per_user,
    )
    if job is None:
        raise ConversationChanged
    await conn.execute(
        "UPDATE agent_threads SET queue_paused_reason = NULL, "
        "queue_settled_job_id = $2 WHERE id = $1",
        thread_id,
        expected_latest_job_id,
    )
    return {"job_id": str(job["id"])}


async def _pause_for_new_ending(
    conn: asyncpg.Connection,
    *,
    thread_id: str,
    thread: asyncpg.Record,
    latest: asyncpg.Record,
) -> bool:
    """Act once on the newest turn's ending; True when that paused the queue."""
    if latest["id"] != thread["queue_settled_job_id"]:
        # Once per ending: continuing past a turn also moves this marker.
        await conn.execute(
            "UPDATE agent_threads SET queue_settled_job_id = $2 WHERE id = $1",
            thread_id,
            latest["id"],
        )
        reason = _PAUSE_FOR_ENDING.get(str(latest["state"]))
        if reason is not None:
            paused = await conn.fetchval(
                PAUSE_QUEUE_SQL + " RETURNING t.queue_paused_reason",
                [thread_id],
                reason,
            )
            if paused is not None:
                return True
    return False


async def _head_to_check(
    conn: asyncpg.Connection,
    *,
    head: asyncpg.Record,
    parent_job_id: str,
    max_queued_turns_per_user: int,
) -> SettleOutcome:
    """Ask the caller to check the first message, unless its owner is at the limit.

    The limit comes first because the check can ask GitHub.
    """
    if await queued_turn_limit_reached(
        conn, user_id=str(head["user_id"]), limit=max_queued_turns_per_user
    ):
        return SettleOutcome(over_limit=True)
    return SettleOutcome(head=pending_message_row(head), parent_job_id=parent_job_id)


async def _key_for_turn(
    conn: asyncpg.Connection, head: asyncpg.Record
) -> tuple[str | None, str | None]:
    """The key and fingerprint a waiting message takes to the turn it becomes."""
    client_request_id = head["client_request_id"]
    if client_request_id is not None and await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM agent_jobs WHERE user_id = $1 AND client_request_id = $2)",
        head["user_id"],
        client_request_id,
    ):
        # The key was spent on another turn since. The message is still sent exactly once, as
        # this commit deletes it.
        return None, None
    return client_request_id, head["client_request_fingerprint"]


#: Of a message ``p``: chosen to go into a running turn and not taken by it yet.
_HANDOFF_WAITING_SQL = f"""p.state = '{PENDING_SENDING}'
    AND p.send_now_requested_at IS NOT NULL AND NOT p.send_now_handed_off"""

#: Of a message's target turn ``j`` and its current attempt ``a``, either of which may be absent:
#: it can no longer take the message.
_TARGET_ENDED_SQL = """(
    j.id IS NULL OR j.state IN ('succeeded', 'failed', 'cancelled') OR j.cancel_requested
    OR (j.state = 'running' AND (
        a.id IS NULL OR a.status <> 'running' OR a.lease_expires_at <= clock_timestamp()
    ))
)"""


def _unleased_sql(seconds: str) -> str:
    """Of a message ``p``: no process claimed its handoff in the last ``seconds``.

    ``begin_send_now`` writes both times alike, and a claim moves ``updated_at`` past the other.
    """
    return f"""(p.updated_at <= p.send_now_requested_at
        OR p.updated_at < clock_timestamp() - make_interval(secs => {seconds}::double precision))"""


#: Of a message ``p``: no message sent into the same turn before it still waits to be delivered.
_FIRST_FOR_TURN_SQL = f"""NOT EXISTS (
    SELECT 1 FROM agent_pending_messages e
    WHERE e.thread_id = p.thread_id AND e.send_now_job_id = p.send_now_job_id
      AND e.state = '{PENDING_SENDING}' AND NOT e.send_now_handed_off
      AND (e.send_now_requested_at, e.position) < (p.send_now_requested_at, p.position)
)"""

#: One message at a time goes into a turn that runs. A message whose turn has ended goes back to
#: the chat's own queue, so none is given up.
SEND_NOW_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.MESSAGES_SENT_NOW,
    f"""
    SELECT CASE WHEN j.state = 'running' AND {_FIRST_FOR_TURN_SQL}
                THEN GREATEST(p.send_now_requested_at, a.started_at,
                              CASE WHEN p.updated_at > p.send_now_requested_at
                                   THEN p.updated_at + make_interval(secs => {HAND_OVER_LEASE_S})
                              END)
           END AS due_since,
           FALSE AS given_up
    FROM agent_pending_messages p
    LEFT JOIN agent_jobs j ON j.id = p.send_now_job_id
    LEFT JOIN agent_attempts a ON a.id = j.current_attempt_id
    WHERE p.send_now_job_id IS NOT NULL AND {_HANDOFF_WAITING_SQL}
      AND NOT ({_TARGET_ENDED_SQL}) AND {_unleased_sql(str(HAND_OVER_LEASE_S))}
    """,
)


def _without_host_sql(seconds: str) -> str:
    """Of a message ``p`` and its turn ``j``: no host had the turn in the last ``seconds``."""
    return f"""(p.send_now_requested_at < clock_timestamp()
            - make_interval(secs => {seconds}::double precision)
        AND NOT EXISTS (
            SELECT 1 FROM agent_attempts ended WHERE ended.job_id = j.id
            AND ended.finished_at >= clock_timestamp()
                - make_interval(secs => {seconds}::double precision)
        ))"""


async def _lock_sent_message(
    conn: Any, *, message_id: str, attempt_id: int | None
) -> tuple[Any, bool]:
    """Lock a message, after the attempt it was sent to and its thread.

    Answers its locked row, ``None`` when it is gone, and whether ``attempt_id`` is the live
    attempt of the turn it was sent into.
    """
    thread_id = await conn.fetchval(
        "SELECT thread_id FROM agent_pending_messages WHERE id = $1", message_id
    )
    if attempt_id is not None:
        await conn.execute("SELECT 1 FROM agent_attempts WHERE id = $1 FOR SHARE", attempt_id)
    await conn.execute("SELECT 1 FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id)
    message = await conn.fetchrow(
        "SELECT send_now_job_id FROM agent_pending_messages WHERE id = $1 FOR UPDATE", message_id
    )
    if message is None or attempt_id is None:
        return message, False
    await conn.execute(
        "SELECT 1 FROM agent_jobs WHERE id = $1 FOR SHARE", message["send_now_job_id"]
    )
    live = await conn.fetchval(
        """
        SELECT j.state = 'running' AND NOT j.cancel_requested
           AND a.status = 'running' AND a.lease_expires_at > clock_timestamp()
        FROM agent_jobs j JOIN agent_attempts a ON a.id = j.current_attempt_id
        WHERE j.id = $1 AND j.thread_id = $2 AND a.id = $3
        """,
        message["send_now_job_id"],
        thread_id,
        attempt_id,
    )
    return message, bool(live)


class PostgresPendingMessageRepository:
    """A thread's pending messages, and the settlement that sends them in order."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def submit_message(
        self,
        *,
        thread_id: str,
        user_id: str,
        prompt: str,
        skill_ids: list[int] | None,
        attachment_ids: list[int] | None,
        model: str | None,
        reasoning_effort: str | None,
        client_request_id: str | None = None,
        client_request_fingerprint: str | None = None,
        require_idle: bool = False,
        expected_latest_job_id: str | None = None,
        reset_reasoning_effort: bool = False,
        skills: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        model_connection_id: str | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> dict[str, Any]:
        """Put one message at the end of the owner's thread's queue.

        Answers ``{"message": row}``; ``{"job_id": id}`` for an idle-only turn
        or when this key already made a turn. Raises, having written nothing,
        ``ConversationNotFound``, ``SessionArchived``, ``ClientRequestConflict``,
        ``AttachmentsUnavailable``, or for an idle-only action
        ``ConversationChanged`` or ``SandboxContextLost``.

        An idle-only action locks its membership, then its sandbox group after
        the thread lock. It requires the expected newest turn, no live turn,
        waiting message, active member or Fork in the shared group. Using the
        resolved skills, attachments and effort choices, it creates the turn
        in this same transaction, never a pending message. It replays its original receipt before these checks,
        but cannot newly queue behind or resume waiting work.

        When nothing in the thread is running this is also the owner deciding
        to continue: a pause is cleared and the newest turn's ending counts as
        seen, so older waiting messages go first and this one follows them. A
        turn its owner has stopped counts as not running, so its ending does
        not pause what they sent since.
        Normal submissions also lock their membership then group before writing
        the queue, if present, so they cannot race an idle-only group's check.

        Raises ``QueuedTurnLimitReached``, having written nothing, when the
        message would become a turn now and the owner already has
        ``max_queued_turns_per_user`` queued turns (0: no limit). A message
        behind a live turn or another message is accepted and waits.
        """
        check_client_request(client_request_id, client_request_fingerprint)
        message_id = new_pending_message_id()
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                thread = await _lock_owned_thread(conn, thread_id=thread_id, user_id=user_id)
                if thread is None:
                    raise ConversationNotFound(thread_id)
                if client_request_id is not None:
                    # Under the thread's lock, which promotion also holds.
                    replayed = await _replayed_on(
                        conn,
                        user_id=user_id,
                        client_request_id=client_request_id,
                        fingerprint=client_request_fingerprint,
                    )
                    if replayed is not None:
                        return replayed
                if thread["archived_at"] is not None:
                    raise SessionArchived
                if require_idle:
                    return await _submit_idle_only(
                        conn,
                        thread_id=thread_id,
                        user_id=user_id,
                        expected_latest_job_id=expected_latest_job_id,
                        prompt=prompt,
                        model=model,
                        model_connection_id=model_connection_id,
                        reasoning_effort=reasoning_effort,
                        reset_reasoning_effort=reset_reasoning_effort,
                        skills=skills,
                        attachments=attachments,
                        client_request_id=client_request_id,
                        client_request_fingerprint=client_request_fingerprint,
                        max_queued_turns_per_user=max_queued_turns_per_user,
                    )
                await _require_room_for_next_turn(
                    conn, thread_id=thread_id, user_id=user_id, limit=max_queued_turns_per_user
                )
                # The idle-only admission fence: a sibling cannot insert waiting work between
                # its empty-queue check and the guarded turn's commit. A chat whose first turn
                # has not reached a host has no group to lock.
                membership = await conn.fetchrow(
                    "SELECT sandbox_id FROM agent_thread_sandbox_memberships "
                    "WHERE thread_id = $1 FOR UPDATE",
                    thread_id,
                )
                if membership is not None:
                    await conn.fetchval(
                        "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
                        membership["sandbox_id"],
                    )
                await _continue_if_idle(conn, thread_id=thread_id)
                await conn.execute(
                    """
                    INSERT INTO agent_pending_messages
                        (id, thread_id, user_id, state, prompt, skill_ids, attachment_ids,
                         model, reasoning_effort, client_request_id,
                         client_request_fingerprint, model_connection_id)
                    VALUES ($1, $2, $3, 'queued', $4, $5::jsonb, $6::jsonb, $7, $8, $9, $10,
                            $11)
                    """,
                    message_id,
                    thread_id,
                    user_id,
                    prompt,
                    _json_or_null(skill_ids),
                    _json_or_null(attachment_ids or None),
                    model,
                    reasoning_effort,
                    client_request_id,
                    client_request_fingerprint,
                    # Only with a model: an inherited model keeps its source.
                    model_connection_id if model else None,
                )
                await _pin_attachments(
                    conn, message_id=message_id, user_id=user_id, attachment_ids=attachment_ids
                )
                message = await read_pending_message(conn, message_id)
        except AttachmentError as exc:
            raise AttachmentsUnavailable(str(exc)) from exc
        except asyncpg.UniqueViolationError as exc:
            # The same key sent to two conversations at once: the loser reads the winner's.
            if exc.constraint_name not in {
                _CLIENT_REQUEST_CONSTRAINT,
                "uq_agent_jobs_client_request",
            }:
                raise
            assert client_request_id is not None
            async with self._pool.acquire() as conn:
                replayed = await _replayed_on(
                    conn,
                    user_id=user_id,
                    client_request_id=client_request_id,
                    fingerprint=client_request_fingerprint,
                )
            if replayed is None:
                raise ClientRequestConflict from exc
            return replayed
        assert message is not None
        return {"message": message}

    async def replayed_message(
        self, *, user_id: str, client_request_id: str, fingerprint: str | None
    ) -> dict[str, Any] | None:
        """The message an owner's key already made, or ``None``.

        ``{"message": row}`` while it waits, ``{"job_id": id}`` once the running turn it was sent
        into has it. One that became a turn of its own is ``replayed_submission``'s. Raises
        ``ClientRequestConflict`` when the key named another submission, or a message its owner
        has deleted.
        """
        async with self._pool.acquire() as conn:
            return await message_made_by_key(
                conn, user_id=user_id, client_request_id=client_request_id, fingerprint=fingerprint
            )

    async def key_holder(self, *, user_id: str, client_request_id: str) -> dict[str, Any] | None:
        """What an owner's key made, whatever the request asked for.

        ``{"message": row}`` while the message waits, ``{"job_id": id}`` once it is a turn, and
        with ``inputs`` too, the messages sent into that turn, once it was sent into one.
        """
        async with self._pool.acquire() as conn:
            # The message first: it leaves in the commit that makes its turn or keeps its key.
            message_id = await conn.fetchval(
                "SELECT id FROM agent_pending_messages "
                "WHERE user_id = $1 AND client_request_id = $2",
                user_id,
                client_request_id,
            )
            if message_id is not None:
                message = await read_pending_message(conn, str(message_id))
                if message is not None:
                    return {"message": message}
            job_id = await conn.fetchval(
                "SELECT id FROM agent_jobs WHERE user_id = $1 AND client_request_id = $2",
                user_id,
                client_request_id,
            )
            if job_id is not None:
                return {"job_id": str(job_id)}
            job_id = await conn.fetchval(
                "SELECT job_id FROM agent_spent_message_keys "
                "WHERE user_id = $1 AND client_request_id = $2",
                user_id,
                client_request_id,
            )
            if job_id is None:
                return None
            inputs = await conn.fetch(
                "SELECT content FROM agent_thread_messages WHERE job_id = $1 AND mid_turn", job_id
            )
        return {"job_id": str(job_id), "inputs": [str(row["content"]) for row in inputs]}

    async def queue_state(self, *, thread_id: str, user_id: str) -> dict[str, Any] | None:
        """The owner's thread's pause reason and messages, or ``None`` if not theirs."""
        async with self._pool.acquire() as conn:
            reason = await conn.fetchrow(
                "SELECT queue_paused_reason FROM agent_threads "
                "WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL",
                thread_id,
                user_id,
            )
            if reason is None:
                return None
            messages = await list_pending_messages(conn, thread_id)
        return {"queue_paused_reason": reason["queue_paused_reason"], "messages": messages}

    async def edit_message(
        self,
        *,
        thread_id: str,
        user_id: str,
        message_id: str,
        revision: int,
        changes: dict[str, Any],
    ) -> dict[str, Any]:
        """Change what a message says or whether it is held, at the revision read.

        ``changes`` holds only what the caller set: ``prompt``, ``skill_ids``,
        ``attachment_ids``, ``model``, ``reasoning_effort`` and ``state``
        (``held`` or ``queued``). Answers ``{"message": row}``. Raises, having
        changed nothing, ``PendingMessageNotFound``, ``PendingMessageChanged``,
        ``PendingMessageHandedOver`` or ``AttachmentsUnavailable``.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            row = await self._lock_for_change(
                conn,
                thread_id=thread_id,
                user_id=user_id,
                message_id=message_id,
                revision=revision,
            )
            state = changes.get("state") or row["state"]
            attachment_ids = (
                changes["attachment_ids"]
                if "attachment_ids" in changes
                else load_json(row["attachment_ids"])
            )
            await conn.execute(
                """
                UPDATE agent_pending_messages
                SET prompt = $2, skill_ids = $3::jsonb, attachment_ids = $4::jsonb,
                    model = $5, reasoning_effort = $6, state = $7, model_connection_id = $8,
                    -- A message put back in line is being tried afresh, so the refusal
                    -- that held it no longer describes it. Nor does a failed "Send now"
                    -- describe one that its owner takes out of the line to edit: with
                    -- an error, a held message is one that was refused.
                    last_error = CASE WHEN $7 = 'queued' OR state = 'queued'
                                      THEN NULL ELSE last_error END,
                    revision = revision + 1, updated_at = NOW()
                WHERE id = $1
                """,
                message_id,
                changes.get("prompt", row["prompt"]),
                _json_or_null(
                    changes["skill_ids"] if "skill_ids" in changes else load_json(row["skill_ids"])
                ),
                _json_or_null(attachment_ids or None),
                changes["model"] if "model" in changes else row["model"],
                changes["reasoning_effort"]
                if "reasoning_effort" in changes
                else row["reasoning_effort"],
                state,
                # The source travels with the model: a changed model takes
                # the source sent with it, null when none was.
                (changes.get("model_connection_id") if changes.get("model") else None)
                if "model" in changes
                else row["model_connection_id"],
            )
            if state == PENDING_HELD:
                await end_wait_for_message(conn, thread_id=thread_id)
            if "attachment_ids" in changes:
                await _pin_attachments(
                    conn,
                    message_id=message_id,
                    user_id=user_id,
                    attachment_ids=attachment_ids,
                )
            message = await read_pending_message(conn, message_id)
        return {"message": message}

    async def delete_message(
        self, *, thread_id: str, user_id: str, message_id: str, revision: int
    ) -> dict[str, Any]:
        """Remove a message at the revision read; its uploads return to staged.

        The uploads are released by the foreign key, in this statement: they go
        back to being ordinary staged uploads, as if never attached. Raises what
        :meth:`edit_message` does, except for uploads.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_for_change(
                conn,
                thread_id=thread_id,
                user_id=user_id,
                message_id=message_id,
                revision=revision,
            )
            await remove_pending_message(conn, thread_id=thread_id, message_id=message_id)
            await end_wait_for_message(conn, thread_id=thread_id)
        return {"deleted": message_id}

    async def resume_queue(self, *, thread_id: str, user_id: str) -> dict[str, Any]:
        """Clear the owner's pause so the queue may move again.

        The ending of a turn that runs on may pause it again; that of a turn its
        owner has already stopped does not.

        Answers ``{"queue_paused_reason": None}``. Raises
        ``ConversationNotFound`` or ``SessionArchived``.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            thread = await _lock_owned_thread(conn, thread_id=thread_id, user_id=user_id)
            if thread is None:
                raise ConversationNotFound(thread_id)
            if thread["archived_at"] is not None:
                raise SessionArchived
            if not await _continue_if_idle(conn, thread_id=thread_id):
                # A turn is still running; its ending will be judged when it comes.
                await conn.execute(
                    "UPDATE agent_threads SET queue_paused_reason = NULL WHERE id = $1",
                    thread_id,
                )
        return {"queue_paused_reason": None}

    async def begin_send_now(
        self, *, thread_id: str, user_id: str, message_id: str, revision: int
    ) -> dict[str, Any]:
        """Choose one waiting message to go into the live turn.

        Under the thread's lock the message must be ``queued`` at the revision
        the owner read and carry no uploads — a turn's uploads arrive with its
        prompt, not in the middle. Then, by what the conversation is doing:

        - nothing is live: this is an ordinary send, so a paused queue
          continues and ``{"idle": True}`` asks the caller to settle it;
        - its newest turn is being stopped: ``SendNowNotRunning`` is raised;
        - a turn is live, running or still waiting for a host: the message
          becomes ``sending``, tied to that turn, and ``{"message", "job_id",
          "attempt_id"}`` names what to hand it to. ``attempt_id`` is ``None``
          until a host has the turn.

        The other refusals, raised with nothing changed, are an edit's, plus
        ``PendingMessageHeld``, ``SendNowHasAttachments``, ``SessionArchived``,
        ``SendNowSkillMismatch`` when it chose other skills than the turn's,
        and ``SendNowModelMismatch`` when the message chose a model or source
        other than the live turn's (it stays queued for its own turn).
        """
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await self._lock_for_change(
                conn,
                thread_id=thread_id,
                user_id=user_id,
                message_id=message_id,
                revision=revision,
            )
            if locked["state"] != PENDING_QUEUED:
                # Held: being edited, or refused and waiting for the owner.
                raise PendingMessageHeld(await _current_message(conn, message_id))
            if load_json(locked["attachment_ids"]):
                raise SendNowHasAttachments
            archived = await conn.fetchval(
                "SELECT archived_at FROM agent_threads WHERE id = $1", thread_id
            )
            if archived is not None:
                raise SessionArchived
            live = await conn.fetchrow(
                "SELECT id, state, cancel_requested, current_attempt_id, model, "
                "model_connection_id, skills FROM agent_jobs "
                f"WHERE thread_id = $1 AND {LIVE_TURN_SQL} ORDER BY turn_no DESC LIMIT 1",
                thread_id,
            )
            if live is None:
                # "Now" with nothing running is simply "next", so a pause goes too.
                await _continue_if_idle(conn, thread_id=thread_id)
                return {"idle": True}
            if live["cancel_requested"]:
                raise SendNowNotRunning
            if not _steerable_into(locked, live):
                # Billed where its owner did not choose, so it waits for its own turn.
                raise SendNowModelMismatch
            if not await _same_skills(conn, locked, live):
                # The turn got its skills with its prompt, so these would be dropped.
                raise SendNowSkillMismatch
            await conn.execute(
                """
                UPDATE agent_pending_messages
                SET state = $2, send_now_job_id = $3, send_now_requested_at = NOW(),
                    send_now_handed_off = FALSE, last_error = NULL,
                    revision = revision + 1, updated_at = NOW()
                WHERE id = $1
                """,
                message_id,
                PENDING_SENDING,
                live["id"],
            )
            running = live["state"] == RUNNING and live["current_attempt_id"] is not None
            return {
                "message": await read_pending_message(conn, message_id),
                "job_id": str(live["id"]),
                "attempt_id": int(live["current_attempt_id"]) if running else None,
            }

    async def claim_send_now_handoff(
        self, *, message_id: str, revision: int, lease_seconds: float
    ) -> dict[str, Any] | None:
        """Lease one running turn's handoff at the revision the caller saw.

        The lease is durable and reclaimable after ``lease_seconds``. Only one
        control-plane process can win a revision; the result names the message,
        target job, and exact current attempt it owns. ``None`` also while a message
        sent into the same turn earlier still waits to be delivered.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            attempt_id = await conn.fetchval(
                "SELECT j.current_attempt_id FROM agent_pending_messages p "
                "JOIN agent_jobs j ON j.id = p.send_now_job_id WHERE p.id = $1",
                message_id,
            )
            if attempt_id is None:
                return None
            _, live = await _lock_sent_message(conn, message_id=message_id, attempt_id=attempt_id)
            if not live:
                return None
            job_id = await conn.fetchval(
                f"""
                UPDATE agent_pending_messages p
                SET revision = revision + 1,
                    updated_at = GREATEST(
                        clock_timestamp(), send_now_requested_at + INTERVAL '1 microsecond'
                    )
                WHERE id = $1 AND revision = $2 AND {_HANDOFF_WAITING_SQL}
                  AND {_unleased_sql("$3")} AND {_FIRST_FOR_TURN_SQL}
                RETURNING send_now_job_id
                """,
                message_id,
                revision,
                lease_seconds,
            )
            if job_id is None:
                return None
            return {
                "message": await read_pending_message(conn, message_id),
                "job_id": str(job_id),
                "attempt_id": int(attempt_id),
            }

    async def recoverable_send_now_handoffs(
        self, *, lease_seconds: float, limit: int = 50, job_id: str | None = None
    ) -> list[dict[str, Any]]:
        """List unclaimed or expired handoffs whose target attempt is running.

        Of each turn, or of ``job_id`` alone, only the message to deliver next, if any may be.
        A process may claim them without holding a lock over sandbox manager I/O.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT p.id, p.revision, p.send_now_job_id
                FROM agent_pending_messages p
                JOIN agent_jobs j ON j.id = p.send_now_job_id
                JOIN agent_attempts a ON a.id = j.current_attempt_id
                WHERE {_HANDOFF_WAITING_SQL} AND NOT ({_TARGET_ENDED_SQL})
                  AND j.state = 'running' AND {_unleased_sql("$1")}
                  AND {_FIRST_FOR_TURN_SQL} AND ($3::text IS NULL OR j.id = $3)
                ORDER BY p.send_now_requested_at, p.position
                LIMIT $2
                """,
                lease_seconds,
                limit,
                job_id,
            )
        return [
            {
                "message_id": str(row["id"]),
                "revision": int(row["revision"]),
                "job_id": str(row["send_now_job_id"]),
            }
            for row in rows
        ]

    async def mark_send_now_handoff_accepted(
        self, *, message_id: str, revision: int, attempt_id: int
    ) -> bool:
        """Record acceptance only for the exact current live, unexpired attempt."""
        async with self._pool.acquire() as conn, conn.transaction():
            _, live = await _lock_sent_message(conn, message_id=message_id, attempt_id=attempt_id)
            if not live:
                return False
            changed = await conn.fetchval(
                f"""
                UPDATE agent_pending_messages p
                SET send_now_handed_off = TRUE, updated_at = clock_timestamp()
                WHERE id = $1 AND revision = $2 AND {_HANDOFF_WAITING_SQL}
                RETURNING TRUE
                """,
                message_id,
                revision,
            )
            return bool(changed)

    async def expired_send_now_handoffs(
        self,
        *,
        wait_seconds: float,
        longest_wait_seconds: float,
        lease_seconds: float,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List reclaimable handoffs whose turn ended or has no host to take them.

        A turn waits for a host ``wait_seconds`` from the message or, if later, from the end of
        its last attempt. One that hosts keep giving back holds a message no longer than
        ``longest_wait_seconds``. A turn that still runs may have taken the message, even once
        its lease has expired or a Stop waits for it: that message is left to the turn's end.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT p.id, p.thread_id, p.revision,
                       CASE WHEN {_TARGET_ENDED_SQL} THEN 'target_ended'
                            WHEN {_without_host_sql("$1")} THEN 'claim_timeout'
                            ELSE 'given_back' END AS reason
                FROM agent_pending_messages p
                LEFT JOIN agent_jobs j ON j.id = p.send_now_job_id
                LEFT JOIN agent_attempts a ON a.id = j.current_attempt_id
                WHERE {_HANDOFF_WAITING_SQL} AND {_unleased_sql("$2")}
                  -- A running turn may have taken it, and only the turn's end knows whether the
                  -- queue may go on with it.
                  AND j.state IS DISTINCT FROM 'running'
                  AND (
                      {_TARGET_ENDED_SQL}
                      OR {_without_host_sql("$1")}
                      OR p.send_now_requested_at < clock_timestamp()
                         - make_interval(secs => $4::double precision)
                  )
                ORDER BY p.send_now_requested_at, p.id
                LIMIT $3
                """,
                wait_seconds,
                lease_seconds,
                limit,
                longest_wait_seconds,
            )
        return [
            {
                "message_id": str(row["id"]),
                "thread_id": str(row["thread_id"]),
                "revision": int(row["revision"]),
                "reason": str(row["reason"]),
            }
            for row in rows
        ]

    async def return_to_queue(
        self,
        *,
        message_id: str,
        revision: int,
        last_error: str | None = None,
        attempt_id: int | None = None,
    ) -> dict[str, Any] | None:
        """Put a message its turn will not take back in line, as it was.

        ``revision`` is the one it took when it was chosen to send now; a
        message the queue has moved on from since — taken by the turn, or
        already back in line — is left alone. ``last_error`` persists a
        recovery status for a request whose original HTTP response is gone.
        ``attempt_id`` additionally fences a live sandbox manager answer to the exact
        live, unexpired attempt it addressed. If that attempt expires during
        sandbox manager I/O, the turn's end decides what becomes of the message. Returns the
        message as it now is, or ``None`` when it is gone.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            message, live = await _lock_sent_message(
                conn, message_id=message_id, attempt_id=attempt_id
            )
            if message is None:
                return None
            if attempt_id is None or live:
                await conn.execute(
                    """
                    UPDATE agent_pending_messages
                    SET state = $3, send_now_job_id = NULL, send_now_requested_at = NULL,
                        send_now_handed_off = FALSE, last_error = $5,
                        revision = revision + 1,
                        updated_at = clock_timestamp()
                    WHERE id = $1 AND state = $2 AND revision = $4
                      AND send_now_handed_off = FALSE
                    """,
                    message_id,
                    PENDING_SENDING,
                    PENDING_QUEUED,
                    revision,
                    last_error[:MAX_PENDING_ERROR_CHARS] if last_error is not None else None,
                )
            return await read_pending_message(conn, message_id)

    async def settle_queue(
        self,
        *,
        thread_id: str,
        prepared: PreparedHead | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> SettleOutcome:
        """Act on the newest turn's ending, and send the first message if it may go.

        One transaction under the thread's lock. A turn that is still running
        means nothing to do. A newest turn that ended ``failed`` or
        ``cancelled`` and has not been acted on pauses a non-empty queue. A
        paused, archived, empty or held-at-the-front queue sends nothing.
        Otherwise the first message becomes the next turn — but only with a
        ``prepared`` check made for exactly that message and that turn; without
        one the outcome names the message and the turn to check.

        While the owner has ``max_queued_turns_per_user`` queued turns (0: no
        limit) the first message stays ``queued``, exactly as it was, and the
        outcome says ``over_limit``. The periodic sweep tries it again.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            # The thread before any of its jobs, as every writer of both takes them.
            thread = await conn.fetchrow(
                "SELECT id, archived_at, queue_paused_reason, queue_settled_job_id "
                "FROM agent_threads WHERE id = $1 AND deleted_at IS NULL FOR NO KEY UPDATE",
                thread_id,
            )
            if thread is None:
                return SettleOutcome()
            live = await conn.fetchval(
                f"SELECT id FROM agent_jobs WHERE thread_id = $1 AND {LIVE_TURN_SQL} LIMIT 1",
                thread_id,
            )
            if live is not None:
                return SettleOutcome(live=True)
            latest = await conn.fetchrow(
                "SELECT id, state FROM agent_jobs WHERE thread_id = $1 "
                "ORDER BY turn_no DESC LIMIT 1 FOR NO KEY UPDATE",
                thread_id,
            )
            # Nothing is live, so a message chosen to go into a turn was not taken by it: the
            # runner stores every event before it ends the turn. It goes back in line.
            await conn.execute(
                """
                UPDATE agent_pending_messages
                SET state = 'queued', send_now_job_id = NULL, send_now_requested_at = NULL,
                    send_now_handed_off = FALSE, last_error = $3,
                    revision = revision + 1, updated_at = NOW()
                WHERE thread_id = $1 AND state = $2
                """,
                thread_id,
                PENDING_SENDING,
                _SEND_NOW_TARGET_ENDED,
            )
            if await _pause_for_new_ending(conn, thread_id=thread_id, thread=thread, latest=latest):
                return SettleOutcome()
            if thread["archived_at"] is not None or thread["queue_paused_reason"] is not None:
                return SettleOutcome()
            head = await conn.fetchrow(
                f"SELECT {PENDING_MESSAGE_COLUMNS} FROM agent_pending_messages "
                "WHERE thread_id = $1 ORDER BY position LIMIT 1 FOR UPDATE",
                thread_id,
            )
            # A held message stops the line where it stands.
            if head is None or head["state"] != PENDING_QUEUED:
                return SettleOutcome()
            if prepared is None or (
                prepared.message_id,
                prepared.revision,
                prepared.parent_job_id,
            ) != (head["id"], head["revision"], latest["id"]):
                return await _head_to_check(
                    conn,
                    head=head,
                    parent_job_id=latest["id"],
                    max_queued_turns_per_user=max_queued_turns_per_user,
                )
            if prepared.error is not None:
                await self._hold(conn, head=head, error=prepared.error)
                return SettleOutcome()
            client_request_id, fingerprint = await _key_for_turn(conn, head)
            try:
                # A savepoint: a refused upload claim undoes the turn, and the message is held.
                async with conn.transaction():
                    job = await insert_follow_up(
                        conn,
                        parent_job_id=str(latest["id"]),
                        user_id=str(head["user_id"]),
                        prompt=str(head["prompt"]),
                        model=prepared.model,
                        model_connection_id=prepared.model_connection_id,
                        reasoning_effort=prepared.reasoning_effort,
                        reset_reasoning_effort=prepared.reset_reasoning_effort,
                        skills=prepared.skills,
                        attachments=prepared.attachments,
                        yield_to_queued=True,
                        client_request_id=client_request_id,
                        client_request_fingerprint=fingerprint,
                        # The uploads this message pinned are its turn's to
                        # claim, and no other turn's.
                        pending_message_id=str(head["id"]),
                        max_queued_turns_per_user=max_queued_turns_per_user,
                    )
            except QueuedTurnLimitReached:
                return SettleOutcome(over_limit=True)
            except (AttachmentError, SandboxContextLost) as exc:
                await self._hold(conn, head=head, error=str(exc))
                return SettleOutcome()
            except (SessionArchived, TurnAlreadyWaiting):
                return SettleOutcome()
            if job is None:
                return SettleOutcome()
            await conn.execute("DELETE FROM agent_pending_messages WHERE id = $1", head["id"])
        return SettleOutcome(job=job, message_id=str(head["id"]))

    @staticmethod
    async def _lock_for_change(
        conn: Any, *, thread_id: str, user_id: str, message_id: str, revision: int
    ) -> Any:
        """Lock a message the owner is changing, or say why it cannot be changed.

        ``PendingMessageChanged`` and ``PendingMessageHandedOver`` carry the message as it is
        now, so the caller can show what won.
        """
        thread = await _lock_owned_thread(conn, thread_id=thread_id, user_id=user_id)
        if thread is None:
            raise PendingMessageNotFound
        row = await conn.fetchrow(
            f"SELECT {PENDING_MESSAGE_COLUMNS} FROM agent_pending_messages "
            "WHERE id = $1 AND thread_id = $2 FOR UPDATE",
            message_id,
            thread_id,
        )
        if row is None:
            raise PendingMessageNotFound
        if int(row["revision"]) != revision:
            raise PendingMessageChanged(await _current_message(conn, message_id))
        if row["state"] == PENDING_SENDING:
            raise PendingMessageHandedOver(await _current_message(conn, message_id))
        return row

    @staticmethod
    async def _hold(conn: Any, *, head: asyncpg.Record, error: str) -> None:
        """Stop the line at a message the platform could not send, and say why."""
        await conn.execute(
            """
            UPDATE agent_pending_messages
            SET state = $2, last_error = $3, revision = revision + 1, updated_at = NOW()
            WHERE id = $1
            """,
            head["id"],
            PENDING_HELD,
            error[:MAX_PENDING_ERROR_CHARS],
        )
        await end_wait_for_message(conn, thread_id=head["thread_id"])

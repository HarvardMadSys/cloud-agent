"""Event rows, and what a landed event writes to the conversation, in the caller's transaction."""

from __future__ import annotations

import json
from operator import itemgetter
from typing import TYPE_CHECKING

from cloud_agent.storage._sql.ledger import usage_summary_sql
from cloud_agent.storage._sql.pending_messages import remove_pending_message
from cloud_agent.storage._sql.trajectory_events import record_events
from cloud_agent_shared.event_payloads import EncodedEventPayload, subagent_owned
from cloud_agent_shared.shared_protocol import USER_MESSAGE_EVENT

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

    from cloud_agent.domain.execution import ReportedEvent

#: Stores the usage projection beside the payload, so usage reads never open the
#: payload again. The parameters are cast because an ``INSERT … SELECT`` does not
#: type them from the target columns. A ``client_seq`` the attempt already
#: stored inserts nothing and returns no id.
_INSERT_EVENT_SQL = f"""
    INSERT INTO agent_job_events
        (job_id, attempt_id, seq, event_type, payload, client_seq, occurred_at, usage_summary)
    SELECT $1::text, $2::bigint,
           (SELECT COALESCE(MAX(seq), 0) + 1 FROM agent_job_events WHERE attempt_id = $2::bigint),
           $3::text, event.payload, $5::bigint, $6::timestamptz,
           {usage_summary_sql("event.payload")}
    FROM (SELECT $4::jsonb AS payload) AS event
    ON CONFLICT (attempt_id, client_seq) WHERE client_seq IS NOT NULL DO NOTHING
    RETURNING id
"""

#: Two or more events ``$3`` to ``$6`` (types, payloads, numbers, times, in order,
#: each number at most once) in one statement. ``stored`` are the numbers the
#: attempt already holds, which insert nothing and come back without a ``seq``;
#: the rest take the next ``seq`` past the attempt's newest, and are matched
#: back to their events by it, since PostgreSQL does not promise the order ids
#: are drawn in. There is no conflict clause: the caller holds the attempt's row
#: lock, so ``stored`` is all there is, and a conflict fails the batch (which
#: the runner sends again whole) rather than leave an event without an id.
_INSERT_EVENTS_SQL = f"""
    WITH stored AS (
        SELECT id, client_seq FROM agent_job_events
        WHERE attempt_id = $2::bigint AND client_seq = ANY($5::bigint[])
    ),
    inserted AS (
        INSERT INTO agent_job_events
            (job_id, attempt_id, seq, event_type, payload, client_seq, occurred_at, usage_summary)
        SELECT $1::text, $2::bigint, newest.seq + row_number() OVER (ORDER BY event.ord),
               event.event_type, event.payload, event.client_seq,
               event.occurred_at, {usage_summary_sql("event.payload")}
        FROM unnest($3::text[], $4::jsonb[], $5::bigint[], $6::timestamptz[])
                 WITH ORDINALITY AS event(event_type, payload, client_seq, occurred_at, ord),
             (SELECT COALESCE(MAX(seq), 0) AS seq FROM agent_job_events
              WHERE attempt_id = $2::bigint) AS newest
        WHERE NOT EXISTS (SELECT FROM stored WHERE stored.client_seq = event.client_seq)
        ORDER BY event.ord
        RETURNING id, seq
    )
    SELECT id, seq, NULL::bigint AS client_seq FROM inserted
    UNION ALL
    SELECT id, NULL, client_seq FROM stored
"""


def payload_json(payload: dict[str, Any] | None) -> str | None:
    """The JSON text ``payload`` is stored as.

    A request's payload carries the text its bound measured
    (:class:`~cloud_agent_shared.event_payloads.EncodedEventPayload`), so it is
    not encoded again here.
    """
    if payload is None:
        return None
    if isinstance(payload, EncodedEventPayload):
        return payload.json
    return json.dumps(payload)


async def insert_events(
    conn: Any,
    *,
    job_id: str,
    attempt_id: int,
    events: Sequence[ReportedEvent],
) -> list[tuple[int, bool]]:
    """Insert events in order, and add what those that land say to the attempt's log.

    Returns and expects what :func:`_insert_rows` does.
    """
    stored = await _insert_rows(conn, job_id=job_id, attempt_id=attempt_id, events=events)
    landed = {event_id: event for event, (event_id, now) in zip(events, stored, strict=True) if now}
    if landed:
        await record_events(conn, attempt_id, list(landed.values()), first_id=min(landed))
    return stored


async def _insert_rows(
    conn: Any,
    *,
    job_id: str,
    attempt_id: int,
    events: Sequence[ReportedEvent],
) -> list[tuple[int, bool]]:
    """Insert events in one statement, in order.

    Returns each event's id and whether it landed now, in the order given: an
    ``event_seq`` the attempt already holds answers with its row, and one the
    batch repeats lands with its first event, the others answering with that
    row. The caller holds the attempt's row lock, as every writer of its events
    must, and runs :func:`mirror_landed_event` for each event that landed.

    One event takes the single insert, which costs less than the batch
    statement for one row; most uploads of a streaming answer carry one.
    """
    if len(events) < 2:
        return [
            await _insert_row(conn, job_id=job_id, attempt_id=attempt_id, event=event)
            for event in events
        ]
    firsts: dict[int, int] = {}
    sent = []
    for index, event in enumerate(events):
        client_seq = event.event_seq
        if client_seq is None or client_seq not in firsts:
            sent.append(index)
        if client_seq is not None:
            firsts.setdefault(client_seq, index)
    rows = await conn.fetch(
        _INSERT_EVENTS_SQL,
        job_id,
        attempt_id,
        [events[index].event_type for index in sent],
        [payload_json(events[index].payload) for index in sent],
        [events[index].event_seq for index in sent],
        [events[index].occurred_at for index in sent],
    )
    held = {row["client_seq"]: int(row["id"]) for row in rows if row["seq"] is None}
    inserted = sorted((row for row in rows if row["seq"] is not None), key=itemgetter("seq"))
    if len(inserted) != len(sent) - len(held):
        # Cannot happen under the attempt's lock; say so rather than run out of rows below.
        raise RuntimeError(
            f"a batch of {len(sent)} events inserted {len(inserted)} rows"
            f" and found {len(held)} stored"
        )
    fresh = iter(inserted)
    answers: list[tuple[int, bool]] = []
    for index, event in enumerate(events):
        client_seq = event.event_seq
        if client_seq in held:
            answers.append((held[client_seq], False))
        elif client_seq is not None and firsts[client_seq] != index:
            answers.append((answers[firsts[client_seq]][0], False))
        else:
            answers.append((int(next(fresh)["id"]), True))
    return answers


async def _insert_row(
    conn: Any, *, job_id: str, attempt_id: int, event: ReportedEvent
) -> tuple[int, bool]:
    """Insert one row; its id, and whether it landed now rather than before."""
    event_id = await conn.fetchval(
        _INSERT_EVENT_SQL,
        job_id,
        attempt_id,
        event.event_type,
        payload_json(event.payload),
        event.event_seq,
        event.occurred_at,
    )
    if event_id is not None:
        return int(event_id), True
    existing = await conn.fetchval(
        "SELECT id FROM agent_job_events WHERE attempt_id = $1 AND client_seq = $2",
        attempt_id,
        event.event_seq,
    )
    return int(existing), False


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


def mirrors_answer(event_type: str, payload: dict[str, Any] | None) -> bool:
    """Whether an event that lands becomes an assistant message in the transcript.

    The main agent's answer does, when it has text. A child agent's reply does
    not: goal reporting and fallback reads would take it for the main answer.
    """
    text = (payload or {}).get("text")
    return (
        event_type == "message"
        and isinstance(text, str)
        and bool(text.strip())
        and not subagent_owned(payload)
    )


async def mirror_landed_event(
    conn: Any,
    *,
    job_id: str,
    event_id: int,
    event_type: str,
    payload: dict[str, Any] | None,
) -> None:
    """Copy an event that just landed into the conversation's transcript, if it belongs there.

    The main agent's answer becomes an assistant message, and a message the
    owner sent into the turn moves from the queue to the transcript.

    An answer moves its conversation's ``updated_at``. The caller wakes the
    owner's tabs for it once its transaction has committed, and the
    conversation's trigger sends nothing from inside: a transaction that
    notifies takes Postgres's notify lock at commit.
    """
    text = (payload or {}).get("text")
    if mirrors_answer(event_type, payload):
        # The conversation is bumped first: the message row's foreign key locks
        # its job, and holding a job while waiting for its conversation
        # deadlocks with a cancel.
        await conn.execute(_BUMP_CONVERSATION_SQL, job_id)
        await conn.execute(
            """
                INSERT INTO agent_thread_messages
                    (thread_id, job_id, role, content, source_event_id, truncated)
                SELECT thread_id, id, 'assistant', $2, $3, $4
                FROM agent_jobs
                WHERE id = $1 AND thread_id IS NOT NULL
                ON CONFLICT (source_event_id) DO NOTHING
                """,
            job_id,
            text,
            event_id,
            (payload or {}).get("truncated") is True,
        )
    elif event_type == USER_MESSAGE_EVENT:
        await _take_message_sent_into_turn(conn, job_id=job_id, event_id=event_id, payload=payload)


async def _take_message_sent_into_turn(
    conn: Any, *, job_id: str, event_id: int, payload: dict[str, Any] | None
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
    message_id = (payload or {}).get("pending_message_id")
    waiting = None
    if isinstance(message_id, str) and message_id:
        waiting = await conn.fetchrow(
            "SELECT prompt FROM agent_pending_messages WHERE id = $1 AND thread_id = $2 FOR UPDATE",
            message_id,
            thread_id,
        )
    text = str(waiting["prompt"]) if waiting is not None else str((payload or {}).get("text") or "")
    if not text.strip():
        return
    await conn.execute(
        """
        INSERT INTO agent_thread_messages
            (thread_id, job_id, role, content, source_event_id, mid_turn)
        VALUES ($1, $2, 'user', $3, $4, TRUE)
        ON CONFLICT (source_event_id) DO NOTHING
        """,
        thread_id,
        job_id,
        text,
        event_id,
    )
    if waiting is not None:
        await remove_pending_message(
            conn, thread_id=thread_id, message_id=str(message_id), taken_by=job_id
        )
    await conn.execute("UPDATE agent_threads SET updated_at = NOW() WHERE id = $1", thread_id)

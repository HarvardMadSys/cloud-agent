"""Event rows, written inside the caller's transaction.

Lifted verbatim from the single storage class this package replaced. Two
capabilities write events -- an attempt reporting its progress, and a snapshot
publish recording its outcome -- so the statement belongs to neither and lives
here, taking the caller's connection as its first argument exactly as it did
as a method.

A runner's batch is stored in one statement (:func:`insert_events`), which
numbers and answers each event as :func:`insert_event` would have one after
another, and leaves each landed event's transcript mirror to its caller.
"""

from __future__ import annotations

import json
from operator import itemgetter
from typing import TYPE_CHECKING

from cloud_agent.storage._sql.ledger import usage_summary_sql
from cloud_agent_shared.event_payloads import EncodedEventPayload, subagent_owned
from cloud_agent_shared.shared_protocol import USER_MESSAGE_EVENT

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

#: The payload is parsed once, and its usage projection is stored with it, so
#: the reads that add a turn's usage up never open the payload again. The
#: parameters are cast because an ``INSERT … SELECT`` does not type them from
#: the target columns the way ``VALUES`` does. A ``client_seq`` the attempt
#: already stored inserts nothing and returns no id.
_INSERT_EVENT_SQL = f"""
    INSERT INTO agent_job_events
        (job_id, attempt_id, seq, event_type, payload, client_seq, usage_summary)
    SELECT $1::text, $2::bigint,
           (SELECT COALESCE(MAX(seq), 0) + 1 FROM agent_job_events WHERE attempt_id = $2::bigint),
           $3::text, event.payload, $5::bigint, {usage_summary_sql("event.payload")}
    FROM (SELECT $4::jsonb AS payload) AS event
    ON CONFLICT (attempt_id, client_seq) WHERE client_seq IS NOT NULL DO NOTHING
    RETURNING id
"""

#: Two or more events ``$3``/``$4``/``$5`` (types, payloads, numbers, in
#: order, each number at most once) in one statement, each stored as the
#: single insert above would store it in turn.
#:
#: * ``stored``: the numbers the attempt already holds, which answer with
#:   their rows' ids and insert nothing. The array lookup keeps both columns
#:   in the index condition whatever the planner estimates.
#: * The rest are ranked in order after that filter, so each takes the next
#:   ``seq`` past the attempt's newest, as one insert after another did.
#:   ``ORDER BY`` draws their ids in that order too, as PostgreSQL does in
#:   practice without promising it, so nothing relies on it: rows are matched
#:   back to their events by ``seq``.
#:
#: The rows come back with ``seq``, those already stored with none. There is no
#: conflict clause: the caller holds the attempt's row lock, which every writer
#: of its events takes first, so ``stored`` is all there is, and a conflict
#: would fail the batch (which the runner sends again whole) rather than leave
#: an event without an id.
_INSERT_EVENTS_SQL = f"""
    WITH stored AS (
        SELECT id, client_seq FROM agent_job_events
        WHERE attempt_id = $2::bigint AND client_seq = ANY($5::bigint[])
    ),
    inserted AS (
        INSERT INTO agent_job_events
            (job_id, attempt_id, seq, event_type, payload, client_seq, usage_summary)
        SELECT $1::text, $2::bigint, newest.seq + row_number() OVER (ORDER BY event.ord),
               event.event_type, event.payload, event.client_seq,
               {usage_summary_sql("event.payload")}
        FROM unnest($3::text[], $4::jsonb[], $5::bigint[])
                 WITH ORDINALITY AS event(event_type, payload, client_seq, ord),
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


async def insert_event(
    conn: Any,
    *,
    job_id: str,
    attempt_id: int,
    event_type: str,
    payload: dict[str, Any] | None,
    client_seq: int | None = None,
) -> int:
    """Insert one event row inside the caller's transaction.

    A ``client_seq`` the attempt has already stored is a retry of a
    response that never arrived: answer with the stored row's id and do
    not run the thread-message mirror again — it ran when the row landed.
    The insert finds that out itself, so a first delivery costs one
    statement and only a retry pays for reading the stored id.

    The caller holds the attempt's row lock, as every writer of an attempt's
    events must: :func:`insert_events` numbers a batch on it, with no conflict
    clause to fall back on.
    """
    event_id, landed = await _insert_row(
        conn,
        job_id=job_id,
        attempt_id=attempt_id,
        event=(event_type, payload, client_seq),
    )
    if landed:
        await mirror_landed_event(
            conn, job_id=job_id, event_id=event_id, event_type=event_type, payload=payload
        )
    return event_id


async def insert_events(
    conn: Any,
    *,
    job_id: str,
    attempt_id: int,
    events: Sequence[tuple[str, dict[str, Any] | None, int | None]],
) -> list[tuple[int, bool]]:
    """Insert ``(event_type, payload, client_seq)`` rows in one statement, in order.

    Returns each event's id and whether it landed now, in the order given.
    Every event is numbered and answered as :func:`insert_event` would have
    numbered and answered it, one after another: a number the attempt holds
    answers with its row, and one the batch repeats lands with its first event,
    the others answering with that row. The caller runs
    :func:`mirror_landed_event` for each event that landed.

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
    for index, (_, _, client_seq) in enumerate(events):
        if client_seq is None or client_seq not in firsts:
            sent.append(index)
        if client_seq is not None:
            firsts.setdefault(client_seq, index)
    rows = await conn.fetch(
        _INSERT_EVENTS_SQL,
        job_id,
        attempt_id,
        [events[index][0] for index in sent],
        [payload_json(events[index][1]) for index in sent],
        [events[index][2] for index in sent],
    )
    held = {row["client_seq"]: int(row["id"]) for row in rows if row["seq"] is None}
    inserted = sorted((row for row in rows if row["seq"] is not None), key=itemgetter("seq"))
    if len(inserted) != len(sent) - len(held):
        # Each number sent is either held or inserted, under the attempt's
        # lock. Say so if that ever breaks, rather than run out of rows below.
        raise RuntimeError(
            f"a batch of {len(sent)} events inserted {len(inserted)} rows"
            f" and found {len(held)} stored"
        )
    fresh = iter(inserted)
    answers: list[tuple[int, bool]] = []
    for index, (_, _, client_seq) in enumerate(events):
        if client_seq in held:
            answers.append((held[client_seq], False))
        elif client_seq is not None and firsts[client_seq] != index:
            answers.append((answers[firsts[client_seq]][0], False))
        else:
            answers.append((int(next(fresh)["id"]), True))
    return answers


async def _insert_row(
    conn: Any,
    *,
    job_id: str,
    attempt_id: int,
    event: tuple[str, dict[str, Any] | None, int | None],
) -> tuple[int, bool]:
    """Insert one row; its id, and whether it landed now rather than before."""
    event_type, payload, client_seq = event
    event_id = await conn.fetchval(
        _INSERT_EVENT_SQL,
        job_id,
        attempt_id,
        event_type,
        payload_json(payload),
        client_seq,
    )
    if event_id is not None:
        return int(event_id), True
    existing = await conn.fetchval(
        "SELECT id FROM agent_job_events WHERE attempt_id = $1 AND client_seq = $2",
        attempt_id,
        client_seq,
    )
    return int(existing), False


#: Names the one row whose owner the writing transaction wakes itself, after
#: its commit, as ``<kind>:<id>``: ``agent_notify_owner_change`` (migration
#: ``0139``) then leaves that row's notification out of the transaction. It is
#: set with ``is_local``, so it ends with the transaction.
OWNER_WAKE_AFTER_COMMIT = "cloud_agent.owner_wake_after_commit"

#: Bumps the conversation of job ``$1`` as the plain statement does, having
#: first named it in :data:`OWNER_WAKE_AFTER_COMMIT`. ``MATERIALIZED``: the
#: setting is made before the update, and so before the update's triggers run.
_BUMP_CONVERSATION_WAKE_AFTER_COMMIT_SQL = f"""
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

    The main agent's answer does, when it has text. A child agent's reply
    stays in the recorded trajectory: mirroring it into the assistant
    transcript would expose it as the main answer in fallback reads and let
    goal reporting consume the child's response.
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
    owner_wake_after_commit: bool = False,
) -> None:
    """Copy an event that just landed into the conversation's transcript, if it belongs there.

    The main agent's answer becomes an assistant message, and a message the
    owner sent into the turn moves from the queue to the transcript. A replayed
    event never comes here: it was copied when its row landed.

    An answer moves its conversation's ``updated_at``, which tells the owner's
    tabs. With ``owner_wake_after_commit`` the caller tells them itself, once
    its transaction has committed, and the conversation's trigger sends nothing
    from inside it: a transaction that notifies takes Postgres's notify lock at
    commit.
    """
    text = (payload or {}).get("text")
    if mirrors_answer(event_type, payload):
        # ``truncated`` travels with the text because it is a fact about the
        # text: the runtime clipped this message, so it is not the model's whole
        # answer and the part that was cut off may be the part that matters. A
        # reader that needs the *final* message — the goal report is one — has
        # to be able to tell that from a message that simply ended.
        #
        # The conversation is bumped first: the message row's foreign key locks
        # its job, and the conversation comes before its jobs. Holding that job
        # while waiting for the conversation deadlocked with a cancel.
        await conn.execute(
            _BUMP_CONVERSATION_WAKE_AFTER_COMMIT_SQL
            if owner_wake_after_commit
            else """
                UPDATE agent_threads t
                SET updated_at = NOW()
                FROM agent_jobs j
                WHERE j.id = $1 AND t.id = j.thread_id
                """,
            job_id,
        )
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

    The turn's host reports the point where the turn took the message; this is
    where the queue lets go of it, whatever state it is in, because the model
    has it now and sending it again would repeat it. The text is the queue's
    own copy while it still has the message. The thread is locked before the
    queue row, the order a settlement takes them in.
    """
    thread_id = await conn.fetchval("SELECT thread_id FROM agent_jobs WHERE id = $1", job_id)
    if thread_id is None:
        return
    await conn.execute("SELECT id FROM agent_threads WHERE id = $1 FOR UPDATE", thread_id)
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
        await conn.execute("DELETE FROM agent_pending_messages WHERE id = $1", message_id)
    await conn.execute("UPDATE agent_threads SET updated_at = NOW() WHERE id = $1", thread_id)

"""Event rows, and what a landed event writes to the conversation, in the caller's transaction.

They are how hosts told of a turn before they wrote its records themselves
(:mod:`cloud_agent.storage._sql.turn_log`).
"""

from __future__ import annotations

import json
from operator import itemgetter
from typing import TYPE_CHECKING

from cloud_agent.storage._sql.trajectory_events import record_events
from cloud_agent.storage._sql.transcript import (
    Source,
    add_answer,
    take_message_sent_into_turn,
)
from cloud_agent_shared.event_payloads import EncodedEventPayload, subagent_owned
from cloud_agent_shared.shared_protocol import USER_MESSAGE_EVENT

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

    from cloud_agent.domain.execution import ReportedEvent

#: A ``client_seq`` the attempt already stored inserts nothing and returns no id.
_INSERT_EVENT_SQL = """
    INSERT INTO agent_job_events
        (job_id, attempt_id, seq, event_type, payload, client_seq, occurred_at)
    VALUES ($1, $2,
            (SELECT COALESCE(MAX(seq), 0) + 1 FROM agent_job_events WHERE attempt_id = $2),
            $3, $4, $5, $6)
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
_INSERT_EVENTS_SQL = """
    WITH stored AS (
        SELECT id, client_seq FROM agent_job_events
        WHERE attempt_id = $2::bigint AND client_seq = ANY($5::bigint[])
    ),
    inserted AS (
        INSERT INTO agent_job_events
            (job_id, attempt_id, seq, event_type, payload, client_seq, occurred_at)
        SELECT $1::text, $2::bigint, newest.seq + row_number() OVER (ORDER BY event.ord),
               event.event_type, event.payload, event.client_seq,
               event.occurred_at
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


def carries_model_usage(event_type: str, payload: dict[str, Any] | None) -> bool:
    """Whether an event tells the tokens of a model call."""
    return event_type == "usage" or isinstance((payload or {}).get("usage"), dict)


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
    """
    said, source = payload or {}, Source(event_id=event_id)
    if mirrors_answer(event_type, payload):
        await add_answer(
            conn,
            job_id=job_id,
            text=said["text"],
            truncated=said.get("truncated") is True,
            source=source,
        )
    elif event_type == USER_MESSAGE_EVENT:
        await take_message_sent_into_turn(
            conn,
            job_id=job_id,
            text=str(said.get("text") or ""),
            message_id=said.get("pending_message_id"),
            source=source,
        )

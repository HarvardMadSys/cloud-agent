"""The log of an attempt whose host writes its records, and what these do to the conversation.

Nothing here notifies anyone: the caller wakes the turn's readers and its owner once its transaction
has committed (``cloud_agent.ports.change_wakes``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, NamedTuple

import asyncpg

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.notices import records_lost
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.events import insert_events
from cloud_agent.storage._sql.fences import lock_live_attempt
from cloud_agent.storage._sql.incidents import ADVANCE_INCIDENT_CURSOR_SQL
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent.storage._sql.transcript import (
    Source,
    add_answer,
    take_message_sent_into_turn,
)
from cloud_agent_shared.trajectory.records import End, Note, Open

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.notices import Notice
    from cloud_agent.domain.record_uploads import RecordUpload
    from cloud_agent.storage._sql.trajectory import Change
    from cloud_agent_shared.trajectory.records import Record
    from cloud_agent_shared.trajectory.spans import Span

logger = get_logger(__name__)

#: Counts the upload ``$2``, unless a later one was, and answers with the last one before it and
#: the turn it is of. No row for an attempt whose host tells of it in events.
_COUNT_SQL = """
    WITH before AS (SELECT job_id, uploads FROM agent_attempts WHERE id = $1),
    counted AS (
        UPDATE agent_attempts a SET uploads = $2 FROM before
        WHERE a.id = $1 AND before.uploads < $2
    )
    SELECT before.uploads AS last, j.id AS job_id, j.user_id, j.thread_id, j.cancel_requested
    FROM before JOIN agent_jobs j ON j.id = before.job_id
    WHERE before.uploads IS NOT NULL
"""

#: The control plane's spans are numbered down from -1, so that it and the host never wait for each
#: other. ``begun`` is the open one with the name ``$2``.
_OWN_SPANS_SQL = """
    SELECT LEAST(MIN(no), 0) - 1 AS next,
           MIN(no) FILTER (WHERE name = $2 AND ended IS NULL) AS begun
    FROM agent_spans WHERE attempt_id = $1 AND no <= 0
"""

#: The notices that are no phase in an event log.
_EVENTS_OF_THEIR_OWN: Final = frozenset({"attempt_aborted", "attempt_superseded"})
#: What the database says of a value that it will refuse again.
_REFUSED: Final = (asyncpg.DataError, asyncpg.IntegrityConstraintViolationError)
#: What it says when the same may go well later. An error of any other kind is a fault of ours.
_NOT_NOW: Final = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError)

#: How often a refused upload is divided. The lease of the turn has to be renewed meanwhile, so a
#: fault that every record has may not take a try for each.
_MOST_TRIES: Final = 64


class StoredUpload(NamedTuple):
    """The turn an upload is of, for what is left to tell once it is committed."""

    job_id: str
    user_id: str
    thread_id: str
    cancel_requested: bool
    #: Whether the main agent answered in it.
    answered: bool = False


async def store_upload(
    conn: Any, *, attempt_id: int, lease_generation: int, upload: RecordUpload
) -> StoredUpload | None:
    """Store what a host sent of a turn, once, fenced by the live lease.

    ``None`` if the attempt no longer holds its lease, or tells of itself in events: then nothing is
    written. An upload that is already stored changes nothing.
    """
    if await lock_live_attempt(conn, attempt_id, lease_generation) is None:
        return None
    row = await conn.fetchrow(_COUNT_SQL, attempt_id, upload.number)
    if row is None:
        return None
    last, *turn = row.values()
    stored = StoredUpload(*turn)
    if upload.number <= last:
        return stored
    notices = []
    if upload.number > last + 1:
        # The host gave these up, and went on.
        notices.append(records_lost(uploads=upload.number - last - 1))
    if upload.unread:
        notices.append(records_lost(unread=list(upload.unread)))
    changes = await _add(conn, attempt_id, upload.records, notices)
    if upload.prompt_delivered:
        # Only now is what the prompt told of the sandbox's incidents told: until it was handed
        # over, the workspace, the uploads and the runtime could still fail.
        await conn.execute(ADVANCE_INCIDENT_CURSOR_SQL, attempt_id)
    if upload.waiting_for_sign_in is not None:
        await set_sign_in_wait(conn, attempt_id, stored.job_id, upload.waiting_for_sign_in)
    answers = [
        await _copy_to_transcript(conn, stored.job_id, attempt_id, change) for change in changes
    ]
    return stored._replace(answered=any(answers))


async def add_notice(conn: Any, *, job_id: str, attempt_id: int, notice: Notice) -> None:
    """Add what the control plane itself says of a turn to its log.

    The caller holds the attempt's row lock.
    """
    if await conn.fetchval("SELECT uploads IS NULL FROM agent_attempts WHERE id = $1", attempt_id):
        event = _as_event(notice)
        await insert_events(conn, job_id=job_id, attempt_id=attempt_id, events=[event])
    else:
        await _add(conn, attempt_id, (), [notice])


def _as_event(notice: Notice) -> ReportedEvent:
    """``notice`` in the log of an attempt whose host tells of it in events."""
    if notice.name in _EVENTS_OF_THEIR_OWN:
        return ReportedEvent.now(notice.name, dict(notice.data))
    return ReportedEvent.now("lifecycle", {"phase": notice.name, **notice.data})


async def note_missing_uploads(conn: Any, attempt_id: int, last: int) -> None:
    """Say in the log that it lacks its end, if the host's upload ``last`` is not stored.

    A later upload shows a gap before it, and only the end of the turn one that nothing followed.
    The caller holds the attempt's row lock.
    """
    stored = await conn.fetchval("SELECT uploads FROM agent_attempts WHERE id = $1", attempt_id)
    if stored is not None and stored < last:
        await _add(conn, attempt_id, (), [records_lost(uploads=last - stored)])


async def _add(
    conn: Any, attempt_id: int, records: Sequence[Record], notices: Sequence[Notice]
) -> list[Change]:
    """Add ``notices`` and then ``records`` to the log.

    Recording never fails a turn: what the log cannot hold is left out of it, which it then says if
    it can hold that.
    """
    own = await _own_records(conn, attempt_id, notices)
    changes, refused = await _append_what_fits(conn, attempt_id, [*own, *records])
    if refused:
        lost = await _own_records(conn, attempt_id, [records_lost(records=refused)])
        await _append_what_fits(conn, attempt_id, lost)
    return changes


async def _append_what_fits(
    conn: Any, attempt_id: int, records: Sequence[Record]
) -> tuple[list[Change], int]:
    """Append ``records`` in order, and count those that the log refuses.

    Of a part that is refused, each half is tried by itself, so that one bad record costs no other.
    """
    changes: list[Change] = []
    refused = tries = 0
    left = [records]
    fault: Exception | None = None
    while left:
        part = left.pop()
        tries += 1
        try:
            async with conn.transaction():
                changes += await append_records(conn, attempt_id, part)
        except Exception as exc:
            if isinstance(exc, _NOT_NOW) and not isinstance(exc, _REFUSED):
                # The caller's transaction is run again, or its host sends the same once more.
                raise
            fault = exc
            middle = len(part) // 2
            if middle and tries < _MOST_TRIES:
                left += [part[middle:], part[:middle]]
            else:
                refused += len(part)
    if fault is not None:
        logger.error(
            "%d records of attempt %s cannot be stored", refused, attempt_id, exc_info=fault
        )
    return changes, refused


async def _own_records(conn: Any, attempt_id: int, notices: Sequence[Notice]) -> list[Record]:
    records: list[Record] = []
    now = datetime.now(UTC)
    for place, notice in enumerate(notices):
        own = await conn.fetchrow(_OWN_SPANS_SQL, attempt_id, notice.ends)
        if own["begun"] is not None:
            records.append(End(no=own["begun"], at=now, data=notice.data))
        else:
            records.append(
                Open(
                    no=own["next"] - place,
                    kind="event",
                    name=notice.name,
                    at=now,
                    state=notice.state,
                    data=notice.data,
                )
            )
    return records


async def _copy_to_transcript(conn: Any, job_id: str, attempt_id: int, change: Change) -> bool:
    """Copy what a record told whole to the conversation, if it belongs there.

    That is each text of the main agent, and a message that its owner sent into the turn. A
    subagent's text does not: goal reporting would take it for the main agent's answer. Nor does one
    that was cut before the agent told all of it. Returns whether it was an answer.
    """
    before, record, span = change
    if (before is not None and before.state != "open") or isinstance(record, Note):
        return False
    source = Source(attempt_id, span.no)
    if span.kind == "message" and isinstance(record, Open):
        await take_message_sent_into_turn(
            conn,
            job_id=job_id,
            text=record.input if isinstance(record.input, str) else "",
            message_id=record.data.get("pending_message_id"),
            source=source,
        )
    elif _is_answer(span, record.output):
        await add_answer(
            conn,
            job_id=job_id,
            text=record.output,
            truncated=span.facts.get("output_truncated") is True,
            source=source,
        )
        return True
    return False


def _is_answer(span: Span, output: Any) -> bool:
    told = isinstance(output, str) and bool(output.strip())
    return span.kind == "text" and span.agent is None and told


async def set_sign_in_wait(conn: Any, attempt_id: int, job_id: str, waits: bool) -> None:
    """Record whether the attempt waits for its owner's sign-in, and tell their open tabs.

    A tab takes a pushed turn only with a new revision, so the turn's row is touched. Its
    conversation is locked first, the order a Stop takes them in.
    """
    changed = await conn.fetchval(
        "UPDATE agent_attempts SET waiting_for_sign_in = $2 "
        "WHERE id = $1 AND waiting_for_sign_in <> $2 RETURNING TRUE",
        attempt_id,
        waits,
    )
    if not changed:
        return
    await conn.execute(
        "SELECT t.id FROM agent_threads t JOIN agent_jobs j ON j.thread_id = t.id "
        "WHERE j.id = $1 FOR NO KEY UPDATE OF t",
        job_id,
    )
    await conn.execute("UPDATE agent_jobs SET updated_at = NOW() WHERE id = $1", job_id)

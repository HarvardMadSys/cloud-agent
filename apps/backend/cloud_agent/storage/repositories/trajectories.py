"""Reading what was recorded of the turns."""

from __future__ import annotations

from itertools import groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.trajectory import (
    Attempt,
    AttemptLog,
    AttemptTrajectory,
    HistoryPage,
    HistoryPlace,
    LogPage,
    LogPlace,
    OwnTurn,
    StoredRecord,
    ToldSpan,
    TurnNews,
    TurnState,
)
from cloud_agent.storage._sql.attempt_totals import (
    JOIN_TOTALS_SQL,
    TOTALS_COLUMNS_SQL,
    totals_of_row,
)
from cloud_agent.storage._sql.jobs import WAITING_FOR_SIGN_IN_SQL
from cloud_agent.storage._sql.trajectory import SPAN_COLUMNS_SQL, span_of_row
from cloud_agent.storage._sql.trajectory_events import whole_sql
from cloud_agent_shared.storable_fields import BIGINT_MAX

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    import asyncpg

    from cloud_agent_shared.trajectory.facts import Kind

#: The turns ``j`` with their attempts ``a``, one row for a turn that has none.
_ATTEMPTS_SQL: Final = f"""
    SELECT j.id AS job_id, a.id, a.attempt_no AS no, a.status, a.continuity_mode, a.context_status,
           a.started_at, a.finished_at, {whole_sql("a.id")} AS whole,
           {TOTALS_COLUMNS_SQL}{{more}}
    FROM agent_jobs j
    LEFT JOIN agent_attempts a ON a.job_id = j.id
    {JOIN_TOTALS_SQL}
"""
_IS_OWN_SQL: Final = """
    j.user_id = $2
    AND EXISTS (SELECT FROM agent_threads t WHERE t.id = j.thread_id AND t.deleted_at IS NULL)
"""

#: Up to ``$3`` attempts, and one row more for each turn that may have none.
_TURNS_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more="")}
    WHERE j.id = ANY($1::text[]) AND {_IS_OWN_SQL}
    ORDER BY j.id, a.attempt_no, a.id
    LIMIT $3 + CARDINALITY($1)
"""

#: The statement's snapshot, as a text that sorts with the time it was taken. The next transaction
#: id only grows, and while it stays, the transactions still running only become fewer.
_VERSION_SQL: Final = """
    LPAD(pg_snapshot_xmax(pg_current_snapshot())::text, 20, '0') || '.' || LPAD(
        (999999 - (SELECT COUNT(*) FROM pg_snapshot_xip(pg_current_snapshot())))::text, 6, '0')
"""
_OWN_TURN_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more=f", j.model_connection_id, {_VERSION_SQL} AS version")}
    WHERE j.id = $1 AND {_IS_OWN_SQL}
    ORDER BY a.attempt_no, a.id
"""
_CONVERSATION_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more="")}
    WHERE j.thread_id = (SELECT thread_id FROM agent_jobs WHERE id = $1) AND {_IS_OWN_SQL}
    ORDER BY j.turn_no, j.id, a.attempt_no, a.id
"""
_TURN_SQL: Final = f"""
    {_ATTEMPTS_SQL.format(more="")} WHERE j.id = $1 ORDER BY a.attempt_no, a.id
"""
_ATTEMPT_SQL: Final = f"{_ATTEMPTS_SQL.format(more='')} WHERE j.id = $1 AND a.id = $2"

_SPANS_SQL: Final = f"""
    SELECT {SPAN_COLUMNS_SQL} FROM agent_spans
    WHERE attempt_id = $1 AND kind = ANY($2::text[])
    ORDER BY opened, no
    LIMIT $3
"""

#: What a conversation is read without: there can be more of these than of all else, and the
#: measurements of an attempt show them.
_NOT_TOLD: Final = ("process", "request")
#: What has a text that arrives in pieces. An event can have one too, which nobody is shown before
#: they ask for its records.
_GROWS: Final = frozenset({"text", "thinking", "tool"})
#: A page ends with the span or record that takes its texts past this many bytes. It is held until
#: its reader has it.
_PAGE_BYTES: Final = 4 * 1024 * 1024
#: The same limit for a live stream's page, which a slow reader keeps for longer. An account may
#: have many streams open, and Python keeps text with an emoji at four bytes a character.
_NEWS_BYTES: Final = 1024 * 1024
#: How many rows a page reads at a time, each of which can be large.
_ROWS_PER_READ: Final = 50
#: The same for a stream. One that keeps up needs one read.
_RECORDS_PER_READ: Final = 16
#: The most attempts of one page. A turn has one, unless its host was lost.
_ATTEMPTS_PER_PAGE: Final = 100

_OWNED_THREAD_SQL = """
    SELECT job.thread_id FROM agent_jobs job
    JOIN agent_threads thread ON thread.id = job.thread_id
    WHERE job.id = $1 AND job.user_id = $2 AND thread.deleted_at IS NULL
"""

#: The attempts a page may have, the newest first, and where the log of each ends: 0 without a whole
#: one.
_LOGS_SQL = f"""
    SELECT a.id, CASE WHEN {whole_sql("a.id")} THEN COALESCE(
        (SELECT MAX(seq) FROM agent_records WHERE attempt_id = a.id), 0
    ) ELSE 0 END AS seq
    FROM agent_attempts a
    WHERE a.thread_id = $1 AND a.id > $2 AND a.id <= $3
    ORDER BY a.id DESC
    LIMIT $4
"""

_HEADS_SQL = f"""
    {_ATTEMPTS_SQL.format(more=", j.turn_no")}
    WHERE a.id = ANY($1::bigint[])
    ORDER BY a.id DESC
"""

#: Spans of the attempts ``$1`` with their texts, past the place ``$3`` and ``$4`` of the first and
#: not past ``$5`` of its log. The spans are picked before a text is read. What a span says by name
#: adds up in the order of its records, as ``cloud_agent_shared.trajectory.spans.contents`` has it.
_TOLD_SPANS_SQL = f"""
    SELECT s.*, opening.value->'input' AS input, ending.value->'output' AS output,
           COALESCE(opening.value->'data', '{{}}') || COALESCE(noted.before, '{{}}')
               || COALESCE(ending.value->'data', '{{}}') || COALESCE(noted.after, '{{}}') AS data
    FROM (
        SELECT attempt_id, {SPAN_COLUMNS_SQL} FROM agent_spans
        WHERE attempt_id = ANY($1::bigint[]) AND kind <> ALL($2::text[])
          AND (attempt_id < $3 OR (opened > $4 AND opened <= $5))
        ORDER BY attempt_id DESC, opened
        LIMIT $6
    ) AS s
    LEFT JOIN agent_records opening ON opening.attempt_id = s.attempt_id AND opening.seq = s.opened
    LEFT JOIN agent_records ending ON ending.attempt_id = s.attempt_id AND ending.seq = s.ended
    LEFT JOIN LATERAL (
        SELECT JSONB_OBJECT_AGG(said.key, said.value ORDER BY note.seq)
                   FILTER (WHERE s.ended IS NULL OR note.seq < s.ended) AS before,
               JSONB_OBJECT_AGG(said.key, said.value ORDER BY note.seq)
                   FILTER (WHERE note.seq > s.ended) AS after
        FROM agent_records note, JSONB_EACH(note.value->'data') AS said
        WHERE note.attempt_id = s.attempt_id AND note.no = s.no AND note.record = 'note'
    ) AS noted ON TRUE
    ORDER BY s.attempt_id DESC, s.opened
"""

#: The texts that grew piece by piece, each of a span that was open from one place of its log to
#: another. A piece with ``reset`` takes the place of those before it.
_GROWN_SQL = """
    SELECT attempt_id, no, TO_JSON(STRING_AGG(value->>'text', '' ORDER BY seq))::text AS output
    FROM (
        SELECT piece.attempt_id, piece.no, piece.seq, piece.value,
               MAX(piece.seq) FILTER (WHERE piece.value ? 'reset')
                   OVER (PARTITION BY piece.attempt_id, piece.no) AS reset_at
        FROM UNNEST($1::bigint[], $2::integer[], $3::integer[], $4::integer[])
                 AS s(attempt_id, no, opened, ended)
        JOIN agent_records piece ON piece.attempt_id = s.attempt_id AND piece.no = s.no
            AND piece.seq > s.opened AND piece.seq <= s.ended AND piece.record = 'grow'
    ) AS piece
    WHERE seq >= COALESCE(reset_at, 0)
    GROUP BY attempt_id, no
"""

#: What the sandbox measured of its processes together, which only the admin pages show, in a form
#: of its own.
_OPEN_VALUE = "r.value #- '{facts,member_window}'"

_RECORD_COLUMNS = "r.attempt_id, r.seq, r.no, r.record, r.at, r.stored_at"

#: The turn, a word for how its attempts stand, and up to ``$5`` records after the one at ``$3`` and
#: ``$4``: one row without a record when there is none. A record nobody is shown has no value, and
#: a log that is not whole has none for anybody.
_NEWS_SQL = f"""
    SELECT j.state, j.current_attempt_id, j.published_pr_url,
           {WAITING_FOR_SIGN_IN_SQL} AS waiting_for_sign_in,
           (
               SELECT STRING_AGG(CONCAT_WS(
                   ' ', id, status, finished_at, continuity_mode, context_status,
                   {whole_sql("agent_attempts.id")}
               ), ',' ORDER BY id)
               FROM agent_attempts WHERE job_id = j.id
           ) AS attempts,
           {_RECORD_COLUMNS},
           CASE WHEN s.kind = ANY($6::text[]) OR (s.kind = 'event' AND r.record = 'grow') THEN NULL
                ELSE {_OPEN_VALUE} END AS value
    FROM agent_jobs j
    LEFT JOIN LATERAL (
        SELECT own.* FROM agent_attempts a
        CROSS JOIN LATERAL (
            SELECT * FROM agent_records
            WHERE attempt_id = a.id AND seq > CASE WHEN a.id = $3 THEN $4 ELSE 0 END
            ORDER BY seq
            LIMIT $5
        ) AS own
        WHERE a.job_id = j.id AND a.id >= $3 AND {whole_sql("a.id")}
        ORDER BY own.attempt_id, own.seq
        LIMIT $5
    ) AS r ON TRUE
    LEFT JOIN agent_spans s ON s.attempt_id = r.attempt_id AND s.no = r.no
    WHERE j.id = $1 AND {_IS_OWN_SQL}
    ORDER BY r.attempt_id, r.seq
"""

#: Whether the turn ``$1``'s attempt ``$2`` has its whole log. No row if the turn has no such attempt.
_IS_WHOLE_SQL = f"""
    SELECT {whole_sql("a.id")} FROM agent_attempts a WHERE a.job_id = $1 AND a.id = $2
"""
_WHOLE_RECORDS_SQL = f"""
    SELECT {_RECORD_COLUMNS}, {_OPEN_VALUE} AS value FROM agent_records r
    WHERE r.attempt_id = $1 AND r.seq > $2 AND ($3::integer[] IS NULL OR r.no = ANY($3))
    ORDER BY r.seq
    LIMIT $4
"""


class PostgresTrajectoryRepository:
    """Turns as the spans that were recorded of them.

    A method without ``user_id`` leaves it to the caller to check who may read the turn.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def attempts(
        self, job_ids: Sequence[str], *, user_id: str, limit: int
    ) -> dict[str, list[Attempt]]:
        """The attempts of each of the user's turns ``job_ids``, oldest first.

        A turn that is not the user's, or that is in a deleted conversation, is left out. An
        answer with ``limit`` attempts or more can lack some.
        """
        return _by_turn(await self._pool.fetch(_TURNS_SQL, job_ids, user_id, limit))

    async def own_turn(self, job_id: str, *, user_id: str) -> OwnTurn | None:
        """The user's turn, or None if it is not theirs or its conversation was deleted."""
        rows = await self._pool.fetch(_OWN_TURN_SQL, job_id, user_id)
        if not rows:
            return None
        return OwnTurn(
            attempts=_by_turn(rows)[job_id],
            model_connection_id=rows[0]["model_connection_id"],
            version=rows[0]["version"],
        )

    async def conversation(self, job_id: str, *, user_id: str) -> dict[str, list[Attempt]] | None:
        """The attempts of every turn in the conversation of ``job_id``, or None as above."""
        return _by_turn(await self._pool.fetch(_CONVERSATION_SQL, job_id, user_id)) or None

    async def turn(self, job_id: str) -> list[Attempt]:
        """The attempts of a turn, oldest first."""
        return _by_turn(await self._pool.fetch(_TURN_SQL, job_id)).get(job_id, [])

    async def attempt(
        self, *, job_id: str, attempt_id: int, kinds: Collection[Kind], limit: int
    ) -> AttemptTrajectory | None:
        """The attempt with its first ``limit`` spans of ``kinds``, or None if the turn has no such."""
        async with self._pool.acquire() as conn:
            # First, so that an attempt that ends meanwhile still reads as running, and is read
            # again.
            row = await conn.fetchrow(_ATTEMPT_SQL, job_id, attempt_id)
            if row is None:
                return None
            attempt = _attempt_of_row(row)
            spans = (
                await conn.fetch(_SPANS_SQL, attempt_id, list(kinds), limit + 1)
                if attempt.whole
                else ()
            )
        return AttemptTrajectory(
            attempt=attempt,
            spans=tuple(map(span_of_row, spans[:limit])),
            cut=len(spans) > limit,
        )

    async def history(
        self,
        *,
        job_id: str,
        user_id: str,
        after: int = 0,
        before: HistoryPlace | None = None,
        limit: int,
    ) -> HistoryPage | None:
        """The newest attempts of the conversation that the user's turn is in, with their spans.

        Processes and requests are left out, and so is the text that an event grew, which is for
        whoever reads its records. A page ends after ``limit`` spans, or with the one that makes it
        large, and so an attempt can be on several, its older spans first.

        :param after: Read only attempts with a higher id.
        :param before: Go on where another page ended.
        :returns: None if the turn is not the user's or its conversation is deleted.
        """
        start = before or HistoryPlace(BIGINT_MAX, 0, 0)
        # One moment for all of it, so that a log ends where its spans say.
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            thread_id = await conn.fetchval(_OWNED_THREAD_SQL, job_id, user_id)
            if thread_id is None:
                return None
            # An attempt without records was told of whole by the page that ended with it.
            newest = start.attempt_id if start.seq else start.attempt_id - 1
            found = await conn.fetch(_LOGS_SQL, thread_id, after, newest, _ATTEMPTS_PER_PAGE)
            ends = {row["id"]: row["seq"] for row in found}
            if ends.get(start.attempt_id):
                ends[start.attempt_id] = start.seq
            told, cut = await _told(conn, ends, start, limit=limit)
            spans = {
                attempt_id: tuple(span for _, span in of_it)
                for attempt_id, of_it in groupby(told, key=itemgetter(0))
            }
            oldest, last = told[-1] if cut else (0, None)
            shown = [
                attempt_id
                for attempt_id, end in ends.items()
                if attempt_id in spans
                # The one that the page before began is told again only if its log is gone.
                or (oldest <= attempt_id and (attempt_id < start.attempt_id or not end))
            ]
            heads = await conn.fetch(_HEADS_SQL, shown)
        if last is not None:
            place = HistoryPlace(oldest, last.span.opened, ends[oldest])
        elif len(found) == _ATTEMPTS_PER_PAGE:
            oldest = found[-1]["id"]
            place = HistoryPlace(oldest, ends[oldest], ends[oldest])
        else:
            place = None
        return HistoryPage(
            attempts=tuple(
                AttemptLog(
                    job_id=row["job_id"],
                    turn_no=row["turn_no"],
                    attempt=_attempt_of_row(row),
                    seq=ends[row["id"]],
                    spans=spans.get(row["id"], ()),
                )
                for row in heads
            ),
            next=place,
        )

    async def news(
        self, *, job_id: str, user_id: str, after: LogPlace, limit: int
    ) -> TurnNews | None:
        """What the log of the user's turn gained after ``after``, and how the turn stands.

        Both are of one moment, unless more may follow. Records of what :meth:`history` leaves out
        are left out. None if the turn is not the user's.
        """
        records: list[StoredRecord] = []
        size, looked = 0, 0
        async with self._pool.acquire() as conn:
            while True:
                wanted = min(_RECORDS_PER_READ, limit - looked)
                rows = await conn.fetch(
                    _NEWS_SQL, job_id, user_id, after.attempt_id, after.seq, wanted, _NOT_TOLD
                )
                if not rows:
                    return None
                turn = rows[0]
                found = [row for row in rows if row["seq"] is not None]
                for row in found:
                    after = LogPlace(row["attempt_id"], row["seq"])
                    if row["value"] is not None:
                        records.append(_record_of_row(row))
                        size += len(row["value"].encode())
                    if size >= _NEWS_BYTES:
                        break
                looked += len(found)
                full = size >= _NEWS_BYTES or looked >= limit
                if full or len(found) < wanted:
                    break
        return TurnNews(
            records=records,
            through=after,
            more=full,
            turn=TurnState(**{name: turn[name] for name in TurnState.__slots__}),
            attempts=turn["attempts"] or "",
        )

    async def records(
        self, *, job_id: str, attempt_id: int, spans: Sequence[int] | None, after: int, limit: int
    ) -> LogPage | None:
        """The attempt's log after the record ``after``, with all that its records say.

        :param spans: Read only the records of these. The caller has checked who may read the turn.
        :returns: None if the turn has no such attempt.
        """
        asked = None if spans is None else list(spans)
        records: list[StoredRecord] = []
        size = 0
        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            whole = await conn.fetchval(_IS_WHOLE_SQL, job_id, attempt_id)
            if whole is None:
                return None
            async for row in conn.cursor(
                _WHOLE_RECORDS_SQL, attempt_id, after, asked, limit, prefetch=_ROWS_PER_READ
            ):
                records.append(_record_of_row(row))
                size += len(row["value"].encode())
                if size >= _PAGE_BYTES:
                    return LogPage(records=records, more=True, whole=whole)
        return LogPage(records=records, more=len(records) == limit, whole=whole)


async def _told(
    conn: Any, ends: dict[int, int], start: HistoryPlace, *, limit: int
) -> tuple[list[tuple[int, ToldSpan]], bool]:
    """Spans after ``start``, each with its attempt's id, and whether more may follow.

    Through a cursor, so that few texts are read that the page does not take.
    """
    told: list[tuple[int, ToldSpan]] = []
    size = 0
    logs = [attempt_id for attempt_id, end in ends.items() if end]
    cursor = await conn.cursor(
        _TOLD_SPANS_SQL, logs, _NOT_TOLD, start.attempt_id, start.opened, start.seq, limit
    )
    while rows := await cursor.fetch(_ROWS_PER_READ):
        grown = await _grown(conn, rows, ends)
        for row in rows:
            attempt_id = row["attempt_id"]
            output = row["output"] or grown.get((attempt_id, row["no"]))
            span = ToldSpan(
                span=span_of_row(row), input=row["input"], output=output, data=row["data"]
            )
            told.append((attempt_id, span))
            size += sum(len(text.encode()) for text in (span.input, output, span.data) if text)
            if size >= _PAGE_BYTES:
                return told, True
    return told, len(told) == limit


async def _grown(conn: Any, rows: list[Any], ends: dict[int, int]) -> dict[tuple[int, int], str]:
    """The texts that those of ``rows`` without an output grew, by attempt and span."""
    growing = [
        (row["attempt_id"], row["no"], row["opened"], row["ended"] or ends[row["attempt_id"]])
        for row in rows
        if row["output"] is None and row["kind"] in _GROWS
    ]
    texts = await conn.fetch(_GROWN_SQL, *zip(*growing, strict=True)) if growing else ()
    return {(text["attempt_id"], text["no"]): text["output"] for text in texts}


def _record_of_row(row: Any) -> StoredRecord:
    return StoredRecord(**{name: row[name] for name in StoredRecord.__slots__})


def _by_turn(rows: Iterable[Any]) -> dict[str, list[Attempt]]:
    """The attempts of each turn in ``rows``, in their order; none for a turn that has none."""
    turns: dict[str, list[Attempt]] = {}
    for row in rows:
        attempts = turns.setdefault(row["job_id"], [])
        if row["id"] is not None:
            attempts.append(_attempt_of_row(row))
    return turns


def _attempt_of_row(row: Any) -> Attempt:
    return Attempt(
        id=row["id"],
        no=row["no"],
        status=row["status"],
        continuity_mode=row["continuity_mode"],
        context_status=row["context_status"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        whole=row["whole"],
        totals=totals_of_row(row) if row["whole"] else None,
    )

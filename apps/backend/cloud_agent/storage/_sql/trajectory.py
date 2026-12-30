"""An attempt's trajectory: the records of its log, and the spans they add up to.

The log is the source. The spans are written with it, in the caller's transaction, by the rules of
:mod:`cloud_agent_shared.trajectory.spans`, so the stored ones always equal what
:func:`~cloud_agent_shared.trajectory.spans.fold` makes of the whole log. No statement here knows
those rules.

Nothing here notifies anyone: the caller wakes the turn's readers once its transaction has
committed (``cloud_agent.ports.change_wakes``).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from cloud_agent.domain.span_sizes import SpanSizes
from cloud_agent.storage._sql.attempt_totals import keep_totals
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.text_tokens import TextSize, size_of
from cloud_agent_shared.trajectory.records import Grow, read_record, write_record
from cloud_agent_shared.trajectory.spans import Span, apply, fold, grown

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from cloud_agent_shared.trajectory.records import End, Note, Open, Record

#: The fields of a span, each a column of its name.
_SPAN_COLUMNS: Final = {
    "no": "integer",
    "kind": "text",
    "name": "text",
    "parent": "integer",
    "agent": "integer",
    "state": "text",
    "started_at": "timestamptz",
    "duration_ms": "bigint",
    "clock": "text",
    "facts": "jsonb",
    "opened": "integer",
    "ended": "integer",
}
SPAN_COLUMNS_SQL: Final = ", ".join(_SPAN_COLUMNS)
#: The sizes of a span's texts (:mod:`cloud_agent.domain.span_sizes`), each told once.
_SIZE_COLUMNS: Final = ("input_chars", "input_estimate", "output_chars", "output_estimate")

#: The records that opened and ended the span ``s``, which hold its texts. ``OFFSET 0`` has each
#: looked up by its key. A plain join reads the whole log for every span while the table's statistics
#: say that it is empty, as they do after it was counted while a transaction filled it.
JOIN_LOG_SQL: Final = "".join(
    f"""
    LEFT JOIN LATERAL (
        SELECT value FROM agent_records WHERE attempt_id = s.attempt_id AND seq = s.{place} OFFSET 0
    ) AS {name} ON TRUE
    """
    for name, place in (("opening", "opened"), ("ending", "ended"))
)
#: What came out of ``s``: the output of its end, or else the text it has grown since the last reset.
#: The range of places keeps it from reading the log past the end of the span.
OUTPUT_SQL: Final = """COALESCE(ending.value->>'output', (
    SELECT STRING_AGG(piece.text, '' ORDER BY piece.seq) FILTER (WHERE piece.resets = 0)
    FROM (
        SELECT r.seq, r.value->>'text' AS text,
               COUNT(*) FILTER (WHERE r.value ? 'reset') OVER (
                   ORDER BY r.seq ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING
               ) AS resets
        FROM agent_records r
        WHERE r.attempt_id = s.attempt_id AND r.no = s.no AND r.record = 'grow'
              AND r.seq > s.opened AND r.seq < COALESCE(s.ended, 2147483647)
    ) AS piece
))"""

#: Adds the records ``$2`` to ``$5`` (numbers, names, times, values, in order) after the newest one,
#: and answers with that one's place, whether the attempt is over and the spans ``$6`` as they were:
#: always one row, without a span when there is none.
_APPEND_SQL = """
    WITH newest AS MATERIALIZED (
        SELECT COALESCE(MAX(seq), 0) AS seq FROM agent_records WHERE attempt_id = $1
    ), added AS (
        INSERT INTO agent_records (attempt_id, seq, no, record, at, value)
        SELECT $1, newest.seq + r.place, r.no, r.record, r.at, r.value
        FROM newest, unnest($2::integer[], $3::text[], $4::timestamptz[], $5::jsonb[])
                 WITH ORDINALITY AS r(no, record, at, value, place)
    )
    SELECT newest.seq,
           (SELECT status <> 'running' FROM agent_attempts WHERE id = $1) AS over, s.*
    FROM newest LEFT JOIN agent_spans s ON s.attempt_id = $1 AND s.no = ANY($6::integer[])
"""

_KEPT_TYPES: Final = (*_SPAN_COLUMNS.values(), *("integer" for _ in _SIZE_COLUMNS))
_KEEP_SPANS_SQL = f"""
    INSERT INTO agent_spans (attempt_id, {SPAN_COLUMNS_SQL}, {", ".join(_SIZE_COLUMNS)})
    SELECT $1, span.*
    FROM unnest({", ".join(f"${n}::{kind}[]" for n, kind in enumerate(_KEPT_TYPES, 2))}) AS span
    ON CONFLICT (attempt_id, no) DO UPDATE
    SET {", ".join(f"{name} = EXCLUDED.{name}" for name in _SPAN_COLUMNS if name != "no")},
        {
    ", ".join(f"{name} = COALESCE(EXCLUDED.{name}, agent_spans.{name})" for name in _SIZE_COLUMNS)
}
"""

#: The pieces of the texts that the spans ``$3`` grew, all after the record at ``$2``.
_GROWN_SQL = """
    SELECT no, value->>'text' AS text, value ? 'reset' AS reset FROM agent_records
    WHERE attempt_id = $1 AND seq > $2 AND record = 'grow' AND no = ANY($3::integer[])
    ORDER BY seq
"""

_RECORDS_SQL = """
    SELECT seq, no, record, at, value FROM agent_records
    WHERE attempt_id = $1 AND seq > $2
    ORDER BY seq
    LIMIT $3
"""

_SPANS_SQL = f"""
    SELECT {SPAN_COLUMNS_SQL} FROM agent_spans WHERE attempt_id = $1 ORDER BY opened, no
"""


class Change(NamedTuple):
    """What one record did to its span."""

    before: Span | None
    record: Open | Note | End
    after: Span


async def append_records(
    conn: Any, attempt_id: int, records: Sequence[Record], *, sum_up: bool = True
) -> list[Change]:
    """Add ``records`` to the attempt's log, in order, and to its spans.

    Returns what each of them did, but for those that grow a text.

    The caller holds the attempt's row lock, as every writer of its log must. Records that only
    grow texts, which most are, cost one statement and touch no span. What an attempt that is over
    adds up to is kept with them, unless the caller has more records and does so after the last.
    """
    if not records:
        return []
    named = sorted({record.no for record in records if not isinstance(record, Grow)})
    rows = await conn.fetch(
        _APPEND_SQL, attempt_id, *zip(*map(_columns, records), strict=True), named
    )
    if not named:
        return []
    held = {row["no"]: span_of_row(row) for row in rows if row["no"] is not None}
    spans, sizes, changes = dict(held), SpanSizes(), list[Change]()
    for position, record in enumerate(records, rows[0]["seq"] + 1):
        if not isinstance(record, Grow):
            before = spans.get(record.no)
            spans[record.no] = after = apply(before, record, position)
            sizes.add(before, record, after)
            changes.append(Change(before, record, after))
    changed = [span for no, span in spans.items() if span != held.get(no)]
    if changed:
        if sizes.grown:
            await _measure_grown(conn, attempt_id, sizes)
        await conn.execute(
            _KEEP_SPANS_SQL,
            attempt_id,
            *([_stored(span, name) for span in changed] for name in _SPAN_COLUMNS),
            *(
                [getattr(told.get(span.no), field, None) for span in changed]
                for told in (sizes.inputs, sizes.outputs)
                for field in TextSize._fields
            ),
        )
        if sum_up and rows[0]["over"]:
            await keep_totals(conn, attempt_id)
    return changes


async def _measure_grown(conn: Any, attempt_id: int, sizes: SpanSizes) -> None:
    """Take the sizes of the texts that spans grew."""
    first = min(span.opened for span in sizes.grown.values())
    pieces: dict[int, list[tuple[str, bool]]] = {}
    for row in await conn.fetch(_GROWN_SQL, attempt_id, first, list(sizes.grown)):
        pieces.setdefault(row["no"], []).append((row["text"], row["reset"]))
    sizes.outputs.update({no: size_of(grown(told)) for no, told in pieces.items()})


async def read_records(
    conn: Any, attempt_id: int, *, after: int = 0, limit: int | None = None
) -> list[tuple[int, Record]]:
    """The records past ``after`` in the attempt's log, oldest first, each with its place."""
    return [
        (
            row["seq"],
            read_record(
                load_json(row["value"])
                | {"record": row["record"], "no": row["no"]}
                | ({} if row["at"] is None else {"at": row["at"].isoformat()})
            ),
        )
        for row in await conn.fetch(_RECORDS_SQL, attempt_id, after, limit)
    ]


async def read_spans(conn: Any, attempt_id: int) -> dict[int, Span]:
    """The attempt's spans by number, in the order they were opened."""
    rows = await conn.fetch(_SPANS_SQL, attempt_id)
    # A log without records has the attempt's own span too.
    return fold(()) | {row["no"]: span_of_row(row) for row in rows}


def _columns(record: Record) -> tuple[int, str, datetime | None, str]:
    """A record's number, name, time and the JSON text of the rest."""
    value = write_record(record)
    value.pop("at", None)
    return value.pop("no"), value.pop("record"), record.at, json.dumps(value)


def span_of_row(row: Any) -> Span:
    """The span that a row with the columns of ``agent_spans`` holds."""
    return Span(**{name: row[name] for name in _SPAN_COLUMNS} | {"facts": load_json(row["facts"])})


def _stored(span: Span, name: str) -> Any:
    value = getattr(span, name)
    return json.dumps(value) if name == "facts" else value

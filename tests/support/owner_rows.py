"""One owner's rows in every table, whatever each table is for.

A test of what erasing an account deletes has to cover the tables its scenario
never writes, and the tables added after it. :func:`add_missing_rows` gives an
owner a row in each table that has none, built from the catalog: a foreign key
copies a row the owner already has, and any other required column holds a value
of its type. :func:`table_rows` reads whole tables, to say which rows came and
went.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

_NUMBERS = {"smallint", "integer", "bigint", "numeric", "real", "double precision"}


async def table_rows(conn: Any, tables: Iterable[str]) -> dict[str, Counter[str]]:
    """Every row of each table, as JSON text."""
    return {
        table: Counter(
            row["row"]
            for row in await conn.fetch(f"SELECT to_jsonb(t)::text AS row FROM {table} AS t")
        )
        for table in tables
    }


async def _foreign_keys(conn: Any, table: str) -> list[Any]:
    """The table's foreign keys, the widest first, whose row the narrower ones must agree with."""
    return await conn.fetch(
        """
        SELECT c.confrelid::regclass::text AS parent,
               array_agg(ca.attname::text ORDER BY k.ord) AS child_cols,
               array_agg(pa.attname::text ORDER BY k.ord) AS parent_cols
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY AS k(ck, pk, ord)
        JOIN pg_attribute ca ON ca.attrelid = c.conrelid AND ca.attnum = k.ck
        JOIN pg_attribute pa ON pa.attrelid = c.confrelid AND pa.attnum = k.pk
        WHERE c.contype = 'f' AND c.conrelid = $1::regclass
        GROUP BY c.oid, c.confrelid
        ORDER BY count(*) DESC, c.oid
        """,
        table,
    )


async def _required_columns(conn: Any, table: str) -> dict[str, str]:
    """The columns an insert must give, each with its type."""
    rows = await conn.fetch(
        "SELECT attname::text AS name, format_type(atttypid, NULL) AS type FROM pg_attribute "
        "WHERE attrelid = $1::regclass AND attnum > 0 AND NOT attisdropped "
        "AND attnotnull AND NOT atthasdef AND attidentity = ''",
        table,
    )
    return {row["name"]: row["type"] for row in rows}


def _value(kind: str, user_id: str) -> Any:
    """A value of the type. Text differs between owners, so that their keys do.

    It is 32 hex digits from a letter on, which most ids, names and digests accept.
    """
    text = "a" + hashlib.sha256(user_id.encode()).hexdigest()[:31]
    if kind.endswith("[]"):
        return []
    if kind in _NUMBERS:
        return 1
    return {
        "text": text,
        "uuid": text,
        "bytea": f"\\x{text}",
        "boolean": False,
        "jsonb": {},
        "xid8": "1",
        "date": "2100-01-01",
        "timestamp with time zone": "2100-01-01T00:00:00Z",
    }[kind]


async def _add_row(
    conn: Any, table: str, user_id: str, own: Mapping[str, list[Any]], given: Mapping[str, Any]
) -> Any:
    """Insert one row of the owner, hung on the rows it already has, and return it."""
    required = await _required_columns(conn, table)
    row = {"user_id": user_id, **given} if "user_id" in required else dict(given)
    for key in await _foreign_keys(conn, table):
        pairs = list(zip(key["child_cols"], key["parent_cols"], strict=True))
        for parent in own.get(key["parent"], []):
            if all(row.get(child, parent[col]) == parent[col] for child, col in pairs):
                row |= {child: parent[col] for child, col in pairs}
                break
    row = {name: _value(kind, user_id) for name, kind in required.items()} | row
    columns = ", ".join(row)
    stored = await conn.fetchval(
        f"INSERT INTO {table} AS t ({columns}) SELECT {columns} "
        f"FROM jsonb_populate_record(NULL::{table}, $1::jsonb) RETURNING to_jsonb(t)::text",
        json.dumps(row),
    )
    return json.loads(stored)


async def add_missing_rows(
    conn: Any,
    tables: Iterable[str],
    *,
    user_id: str,
    before: Mapping[str, Counter[str]],
    given: Mapping[str, Mapping[str, Any]],
) -> None:
    """Give the owner a row in each table that has gained none since ``before`` was read.

    ``given`` holds what a table's own checks ask for, by table: a table whose
    check refuses the plain values fails here, and needs an entry.
    """
    own = {
        table: [json.loads(row) for row in (rows - before[table]).elements()]
        for table, rows in (await table_rows(conn, tables)).items()
    }
    missing = {table for table, rows in own.items() if not rows}
    while missing:
        ready = [
            table
            for table in sorted(missing)
            if not any(
                key["parent"] in missing - {table} for key in await _foreign_keys(conn, table)
            )
        ]
        assert ready, f"these tables need a row of each other: {sorted(missing)}"
        for table in ready:
            own[table] = [await _add_row(conn, table, user_id, own, given.get(table, {}))]
        missing.difference_update(ready)

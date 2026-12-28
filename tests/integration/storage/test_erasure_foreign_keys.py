"""Every foreign key that erasing an account checks is indexed.

For each row it deletes, PostgreSQL looks for rows that still reference it, with an equality on
the columns of the foreign key. Without an index that starts with one of them, each look reads the
whole table or a whole index.
"""

from __future__ import annotations

from typing import Any

import pytest

from cloud_agent.storage._sql.local_erasure import THREAD_KEYED_TABLES, _references, owner_tables

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: Foreign keys left without an index, and why reading the whole table does not matter.
_SMALL = {
    ("agent_environment_bindings", ("team_id",)): "an account is in few teams",
    ("agent_model_connection_scan_keys", ("connection_id",)): "the table is empty and unused",
    ("agent_native_session_edges", ("source_thread_id",)): "nothing writes the table any more",
    ("agent_repository_environment_defaults", ("environment_id",)): (
        "an owner has few environments, and the table one row per repository"
    ),
    ("agent_web_search_admissions", ("job_id", "attempt_id")): "a row lives for a minute",
}

#: Whether table ``$1`` has an index that a search for the columns ``$2`` can start from: a valid
#: one whose first column is among them, of every row or of those where one of them is set.
#: PostgreSQL also reports a condition for an index that has the column in a later place, which it
#: then reads from end to end, so a plan does not tell.
_SEARCHABLE_SQL = """
SELECT EXISTS (
    SELECT 1
    FROM pg_index i
    JOIN pg_attribute first ON first.attrelid = i.indrelid AND first.attnum = i.indkey[0]
    WHERE i.indrelid = $1::text::regclass
      AND i.indisvalid
      AND first.attname = ANY($2::text[])
      AND (i.indpred IS NULL OR EXISTS (
          SELECT 1 FROM unnest($2::text[]) AS col
          WHERE pg_get_expr(i.indpred, i.indrelid) = format('(%I IS NOT NULL)', col)
      ))
)
"""


async def _walked(conn: Any) -> list[tuple[str, tuple[str, ...]]]:
    """The foreign keys that name a table the erasure deletes from."""
    graph = await _references(conn)
    parents: set[str] = set()
    pending = [*await owner_tables(conn), *THREAD_KEYED_TABLES]
    while pending:
        parent = pending.pop()
        if parent not in parents:
            parents.add(parent)
            pending += [reference.child for reference in graph.get(parent, [])]
    return sorted(
        {(ref.child, ref.child_cols) for parent in parents for ref in graph.get(parent, [])}
    )


async def test_an_erasure_reads_no_whole_table_for_each_row_it_deletes(job_pool) -> None:
    async with job_pool.acquire() as conn:
        unindexed = {
            (table, columns)
            for table, columns in await _walked(conn)
            if not await conn.fetchval(_SEARCHABLE_SQL, table, list(columns))
        }
    assert unindexed == set(_SMALL)

"""File Activity chooses its page before pairing it, and answers exactly as before.

The read used to pair every candidate event of the conversation with its result
-- a search of the call's whole attempt for the oldest matching
``tool_result`` -- before it chose its page of ``$5`` rows, so a long attempt
was read again for every call, on every page. It now picks the page from the
rows alone and pairs only that page, reading each attempt the page holds once.

The statement it replaced is kept below, verbatim apart from its name, as the
oracle. The ledger here is built to break a pairing shortcut: calls with no
result, several results for one call, results that land after the next call
or before their own, an id used twice in one attempt, a call re-sent after its
result, ids that are numbers or missing, rows that are not calls but carry an
id, results in another attempt of the same turn or in another turn, other
owners' rows between ours, and many rows recorded at the same instant. Both
statements must return the same rows, columns, values and order for every
owner, page size and cursor, the scan's own continuation included; and the
read built on them the same files, operations and cursors for every sort,
filter and search, page after page.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from tests.integration.storage.test_file_activity_queries import OTHER, OWNER, conversation

from cloud_agent.file_activity.models import FILTERS, SORTS
from cloud_agent.storage._sql.file_activity import (
    CANDIDATE_SQL,
    FILE_ACTIVITY_EVENT_SQL,
    PAYLOAD_SQL,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

REPOSITORY = "cloud_agent.storage.repositories.file_activity"
TOP = 2**63 - 1
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)

#: ``FILE_ACTIVITY_EVENT_SQL`` before the page was chosen first: the oracle.
_PAIRED_BEFORE_PAGED_SQL = rf"""
    /* file_activity_events */
    SELECT e.id, e.event_type, e.attempt_id, e.seq, e.job_id, e.created_at,
           {PAYLOAD_SQL} AS payload,
           result.id AS result_id,
           (result.payload->>'is_error')::boolean AS result_error,
           left(COALESCE(result.payload->>'content', ''), 4000) AS result_content,
           -- A structural skeleton of the result, for image evidence. Bulky
           -- string values of the payload fields (a base64 body, a text body)
           -- are replaced by a marker, so the block's own type and media type
           -- survive without the body moving. The string token is JSON's own
           -- grammar — the valid escape set, or \u plus four hex digits, and
           -- no raw control characters — so valid input stays valid and
           -- malformed input stays malformed for the reducer's json.loads.
           left(regexp_replace(regexp_replace(regexp_replace(
                 COALESCE(result.payload->>'content', ''),
                 '"data"[ \t\r\n]*:[ \t\r\n]*"(?:[^"\\[:cntrl:]]|\\["\\/bfnrt]|\\u[0-9A-Fa-f]{{4}})*"',
                 '"data":""', 'g'),
                 '"text"[ \t\r\n]*:[ \t\r\n]*"(?:[^"\\[:cntrl:]]|\\["\\/bfnrt]|\\u[0-9A-Fa-f]{{4}})*"',
                 '"text":""', 'g'),
                 '"content"[ \t\r\n]*:[ \t\r\n]*"(?:[^"\\[:cntrl:]]|\\["\\/bfnrt]|\\u[0-9A-Fa-f]{{4}})*"',
                 '"content":""', 'g'),
                 4000) AS result_skeleton
    FROM agent_job_events e
    JOIN agent_jobs j ON j.id = e.job_id AND j.thread_id = $1 AND j.user_id = $2
    JOIN agent_threads t ON t.id = j.thread_id AND t.deleted_at IS NULL
    LEFT JOIN agent_attempts a ON a.id = e.attempt_id
    LEFT JOIN LATERAL (
        SELECT r.id, r.payload
        FROM agent_job_events r
        WHERE r.attempt_id = e.attempt_id
          AND r.event_type = 'tool_result'
          AND r.payload->>'tool_use_id' = e.payload->>'id'
        ORDER BY r.id
        LIMIT 1
    ) result ON TRUE
    WHERE {CANDIDATE_SQL}
      AND e.id < $4
    ORDER BY e.id DESC
    LIMIT $5
"""

Row = tuple[str, Any]


def call(tool: str, call_id: Any, **arguments: Any) -> Row:
    return ("tool_use", {"name": tool, "id": call_id, "input": arguments})


def result(call_id: Any, content: str = "ok", *, error: bool = False) -> Row:
    return ("tool_result", {"tool_use_id": call_id, "content": content, "is_error": error})


def file_change(method: str, item_id: str, status: str, **extra: Any) -> Row:
    item = {
        "id": item_id,
        "type": "fileChange",
        "status": status,
        "changes": [{"path": "src/n.py", "kind": {"type": "update"}, "diff": "@@\n-a\n+b\n+c\n"}],
    }
    notification = {"method": method, "params": {"item": item}}
    return ("raw", {"protocol": "codex-app-server", "notification": notification, **extra})


async def _attempt(conn, job_id: str) -> int:
    return await conn.fetchval("SELECT id FROM agent_attempts WHERE job_id = $1", job_id)


async def _record(conn, job_id: str, attempt_id: int, at: datetime, rows: list[Row]) -> None:
    """Rows after the attempt's last one, all recorded at the same instant."""
    start = await conn.fetchval(
        "SELECT COALESCE(MAX(seq), 0) FROM agent_job_events WHERE attempt_id = $1", attempt_id
    )
    for offset, (kind, payload) in enumerate(rows, start=1):
        await conn.execute(
            "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload, created_at)"
            " VALUES ($1, $2, $3, $4, $5::jsonb, $6)",
            job_id,
            attempt_id,
            start + offset,
            kind,
            json.dumps(payload),
            at,
        )


async def _ledger(db, store) -> None:
    """Three turns of ``fa_eq``, the second retried, between other conversations."""
    first, second, third = await conversation(db, store, "fa_eq", turns=3)
    [theirs] = await conversation(db, store, "fa_eq_theirs", user_id=OTHER)
    [gone] = await conversation(db, store, "fa_eq_gone")
    image = json.dumps(
        [
            {"type": "text", "text": 'a "quoted" caption'},
            {"type": "image", "source": {"media_type": "image/png", "data": "Q" * 9_000}},
        ]
    )
    async with db.acquire() as conn:
        one = await _attempt(conn, first)
        retried = await _attempt(conn, second)
        three = await _attempt(conn, third)
        other = await _attempt(conn, theirs)
        deleted = await _attempt(conn, gone)
        # The second turn's first attempt was superseded by a retry still running.
        await conn.execute("UPDATE agent_attempts SET status = 'superseded' WHERE id = $1", retried)
        retry = await conn.fetchval(
            """
            INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner,
                lease_generation, lease_expires_at, status, started_at)
            VALUES ($1, 'fa_eq', 2, 'fa-test', 2, NOW() + INTERVAL '1 hour', 'running', $2)
            RETURNING id
            """,
            second,
            T0,
        )
        await _record(
            conn,
            first,
            one,
            T0,
            [
                ("lifecycle", {"phase": "started", "cwd": "/w"}),
                call("Read", "c1", file_path="a.ts"),
                # Several results for one call: the oldest is its result.
                result("c1", "first"),
                result("c1", "second", error=True),
                # A call that was never answered.
                call("Write", "c2", file_path="b.ts", content="x\ny\n"),
                # Results that land after the next call, in the other order.
                call("Read", "c3", file_path="c.ts"),
                call("Edit", "c4", file_path="c.ts", old_string="a", new_string="b\nc"),
                result("c4"),
                result("c3", "late"),
                # A result recorded before its own call.
                result("c5", "early"),
                call("Grep", "c5", pattern="TODO", file_path="d.ts"),
                # Not file activity: never a page row, though it has a result.
                call("Bash", "sh1", command="cat a.ts"),
                result("sh1", "contents"),
                ("message", {"text": "Looking at the files."}),
                ("usage", {"usage": {"input_tokens": 10, "output_tokens": 2}}),
            ],
        )
        # Another owner's conversation reuses the call ids, between our rows.
        await _record(
            conn,
            theirs,
            other,
            T0,
            [
                ("lifecycle", {"phase": "started", "cwd": "/theirs"}),
                call("Read", "c1", file_path="a.ts"),
                result("c1", "theirs"),
                call("Read", "dup", file_path="e.ts"),
            ],
        )
        await _record(conn, gone, deleted, T0, [call("Read", "c1", file_path="a.ts"), result("c1")])
        await _record(
            conn,
            first,
            one,
            T0 + timedelta(minutes=1),
            [
                # One id used for two calls in one attempt: both take the oldest
                # result, as a search of the attempt by id always did.
                call("Read", "dup", file_path="e.ts"),
                result("dup", "one"),
                call("Read", "dup", file_path="f.ts"),
                result("dup", "two", error=True),
                # A call re-sent after its result.
                call("Edit", "c6", file_path="g.ts", old_string="1", new_string="2"),
                result("c6"),
                call("Edit", "c6", file_path="g.ts", old_string="1", new_string="2"),
                # A numeric id, answered by the same id as text.
                ("tool_use", {"name": "Read", "id": 7, "input": {"file_path": "h.ts"}}),
                ("tool_result", {"tool_use_id": "7", "content": "seven", "is_error": False}),
                # No id, and a result naming none.
                call("Read", None, file_path="i.ts"),
                ("tool_use", {"name": "Read", "input": {"file_path": "j.ts"}}),
                ("tool_result", {"tool_use_id": None, "content": "orphan"}),
                ("tool_result", ["not", "an", "object"]),
                # Rows that are not calls but carry an id are paired by it too.
                ("lifecycle", {"phase": "note", "cwd": "/w", "id": "c3"}),
                file_change("item/completed", "fc0", "completed", id="c4"),
            ],
        )
        await _record(
            conn,
            second,
            retried,
            T0 + timedelta(minutes=2),
            [
                ("lifecycle", {"phase": "started", "cwd": "/w2"}),
                # Answered only by the retry: another attempt never pairs.
                call("Read", "t2", file_path="k.ts"),
                call("Write", "t3", file_path="k.ts", content="z"),
                result("t3"),
            ],
        )
        await _record(conn, theirs, other, T0 + timedelta(minutes=2), [result("dup", "theirs")])
        await _record(
            conn,
            second,
            retry,
            T0 + timedelta(minutes=2),
            [
                ("lifecycle", {"phase": "started", "cwd": "/w2"}),
                result("t2", "retried"),
                call("Read", "t2", file_path="k.ts"),
                # Unanswered while the attempt runs: pending, not completed.
                call("Write", "p1", file_path="l.ts", content="q"),
                # An id another turn used: paired within this attempt only.
                call("Read", "c1", file_path="a.ts"),
                result("c1", "turn two"),
            ],
        )
        await _record(
            conn,
            third,
            three,
            T0 + timedelta(minutes=3),
            [
                ("lifecycle", {"phase": "started", "cwd": "/w"}),
                file_change("item/started", "fc1", "inProgress"),
                file_change("item/completed", "fc1", "completed"),
                call("Read", "img", file_path="logo.png"),
                result("img", image),
                call("Read", "big", file_path="big.txt"),
                result("big", "line\n" * 2_000),
                call("Write", "w9", file_path="m1.ts", content="no"),
                result("w9", "denied", error=True),
                # The first turn's unanswered call id, answered in this turn.
                call("Read", "c2", file_path="b.ts"),
                result("c2"),
                *[
                    row
                    for index in range(12)
                    for row in [call("Read", f"r{index}", file_path=f"m{index % 4}.ts")]
                    + ([] if index % 5 == 0 else [result(f"r{index}", f"r{index}")])
                ],
            ],
        )
        await conn.execute("UPDATE agent_threads SET deleted_at = NOW() WHERE id = 'fa_eq_gone'")


async def _page(conn, sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in await conn.fetch(sql, *args)]


async def test_every_page_and_cursor_reads_the_same_rows(ledger_db, ledger_store):
    await _ledger(ledger_db, ledger_store)
    async with ledger_db.acquire() as conn:
        ids = [row["id"] for row in await conn.fetch("SELECT id FROM agent_job_events ORDER BY id")]
        cursors = [TOP, *ids, ids[-1] + 1, ids[0]]
        pages = 0
        for limit in (1, 2, 3, 5, 500):
            for before in cursors:
                args = ("fa_eq", OWNER, 60_000, before, limit)
                new = await _page(conn, FILE_ACTIVITY_EVENT_SQL, *args)
                assert new == await _page(conn, _PAIRED_BEFORE_PAGED_SQL, *args), args
                pages += bool(new)
        assert pages > 100
        # Another owner, a deleted conversation and a tight text bound.
        for args in (
            ("fa_eq", OTHER, 60_000, TOP, 500),
            ("fa_eq_theirs", OTHER, 60_000, TOP, 500),
            ("fa_eq_theirs", OWNER, 60_000, TOP, 500),
            ("fa_eq_gone", OWNER, 60_000, TOP, 500),
            ("fa_eq", OWNER, 3, TOP, 500),
        ):
            new = await _page(conn, FILE_ACTIVITY_EVENT_SQL, *args)
            assert new == await _page(conn, _PAIRED_BEFORE_PAGED_SQL, *args), args


async def test_the_pairs_are_the_oldest_result_of_the_calls_own_attempt(ledger_db, ledger_store):
    """What the oracle answers on this ledger, so the comparison is not vacuous."""
    await _ledger(ledger_db, ledger_store)
    async with ledger_db.acquire() as conn:
        rows = await _page(conn, FILE_ACTIVITY_EVENT_SQL, "fa_eq", OWNER, 60_000, TOP, 500)
    pairs: dict[tuple[int, str], list[str | None]] = {}
    for row in rows:
        payload = json.loads(row["payload"])
        if row["event_type"] == "tool_use" and payload.get("tool_id"):
            answer = row["result_content"] if row["result_id"] else None
            pairs.setdefault((payload["turn_no"], payload["tool_id"]), []).append(answer)
    assert pairs[(1, "c1")] == ["first"]
    assert pairs[(1, "c2")] == [None]
    assert pairs[(1, "c3")] == ["late"]
    assert pairs[(1, "c5")] == ["early"]
    assert pairs[(1, "dup")] == ["one", "one"]
    assert pairs[(1, "c6")] == ["ok", "ok"]
    assert pairs[(1, "7")] == ["seven"]
    assert pairs[(2, "t2")] == ["retried", None]
    assert pairs[(2, "p1")] == [None]
    assert pairs[(2, "c1")] == ["turn two"]
    assert pairs[(3, "c2")] == ["ok"]
    assert (1, "sh1") not in pairs
    lifecycle = [row for row in rows if row["event_type"] == "lifecycle" and row["result_id"]]
    raw = [row for row in rows if row["event_type"] == "raw" and row["result_id"]]
    assert [row["result_content"] for row in lifecycle + raw] == ["late", "ok"]


async def _scan(conn, sql: str, limit: int) -> list[tuple[list[dict[str, Any]], int]]:
    """The repository's continuation: each page starts below the last one's id."""
    pages = []
    before = TOP
    while True:
        page = await _page(conn, sql, "fa_eq", OWNER, 60_000, before, limit)
        if not page:
            return pages
        before = int(page[-1]["id"])
        pages.append((page, before))
        if len(page) < limit:
            return pages


async def test_the_scan_continues_through_the_same_pages(ledger_db, ledger_store):
    await _ledger(ledger_db, ledger_store)
    async with ledger_db.acquire() as conn:
        [(whole, _)] = await _scan(conn, FILE_ACTIVITY_EVENT_SQL, 500)
        for limit in (1, 2, 3, 4, 7, 500):
            new = await _scan(conn, FILE_ACTIVITY_EVENT_SQL, limit)
            assert new == await _scan(conn, _PAIRED_BEFORE_PAGED_SQL, limit), limit
            # Page after page, the continuation neither repeats nor skips a row.
            assert [row for page, _ in new for row in page] == whole


def _operations(scan) -> dict[str, Any]:
    return {
        "operations": [operation.model_dump() for operation in scan.operations],
        "counts": (scan.turns, scan.attempts, scan.events_scanned, scan.capped),
    }


async def test_the_scanned_operations_are_the_same_at_every_page_size_and_bound(
    ledger_db, ledger_store, monkeypatch
):
    await _ledger(ledger_db, ledger_store)
    queries = ledger_store.file_activity_queries
    for page_size in (1, 2, 3, 500):
        for bound in (9, 20_000):
            monkeypatch.setattr(f"{REPOSITORY}.EVENT_PAGE", page_size)
            monkeypatch.setattr(f"{REPOSITORY}.MAX_SCAN_EVENTS", bound)
            scans = []
            for sql in (FILE_ACTIVITY_EVENT_SQL, _PAIRED_BEFORE_PAGED_SQL):
                monkeypatch.setattr(f"{REPOSITORY}.FILE_ACTIVITY_EVENT_SQL", sql)
                scan = await queries._read_scoped(
                    thread_id="fa_eq",
                    user_id=OWNER,
                    preview_chars=60_000,
                    deadline=time.monotonic() + 60,
                )
                scans.append(_operations(scan))
            assert scans[0] == scans[1], (page_size, bound)
            assert scans[0]["counts"][3] is (bound == 9)


def _view(view) -> dict[str, Any] | None:
    return None if view is None else view.model_dump(exclude={"generated_at"})


async def _every_page(queries, **options: Any) -> list[dict[str, Any] | None]:
    """A list from its first page through each "load more", as the panel reads it."""
    pages = []
    cursor = None
    while True:
        view = await queries.file_activity(cursor=cursor, **options)
        pages.append(_view(view))
        if view is None or view.next_cursor is None:
            return pages
        cursor = view.next_cursor


async def _every_operation(queries, path: str) -> list[dict[str, Any] | None]:
    pages = []
    cursor = None
    while True:
        page = await queries.file_operations(
            job_id="fa_eq-j3", user_id=OWNER, path=path, cursor=cursor, limit=1
        )
        pages.append(None if page is None else page.model_dump())
        if page is None or page.next_cursor is None:
            return pages
        cursor = page.next_cursor


async def _everything(queries) -> list[Any]:
    """Every sort, filter and search, a file at a time, and each file's operations."""
    read = []
    for sort in SORTS:
        for filter_key in FILTERS:
            for q in ("", "a.ts", "m", "/w2/", "nothing-matches"):
                read.append(
                    await _every_page(
                        queries,
                        job_id="fa_eq-j3",
                        user_id=OWNER,
                        sort=sort,
                        filter_key=filter_key,
                        q=q,
                        limit=1 if q else 4,
                    )
                )
    [whole] = await _every_page(
        queries, job_id="fa_eq-j1", user_id=OWNER, sort="path", filter_key="all", q="", limit=100
    )
    assert whole is not None
    for row in whole["files"]:
        read.append(await _every_operation(queries, row["path"]))
    read.append(await _every_operation(queries, "/w/never-touched.ts"))
    # Not the caller's, or deleted: absent either way.
    for job_id, user_id in (
        ("fa_eq-j1", OTHER),
        ("fa_eq_theirs-j1", OWNER),
        ("fa_eq_gone-j1", OWNER),
    ):
        read.append(
            await _every_page(
                queries,
                job_id=job_id,
                user_id=user_id,
                sort="active",
                filter_key="all",
                q="",
                limit=4,
            )
        )
    return read


async def test_every_sort_filter_search_and_load_more_reads_the_same(
    ledger_db, ledger_store, monkeypatch
):
    await _ledger(ledger_db, ledger_store)
    queries = ledger_store.file_activity_queries
    new = await _everything(queries)
    monkeypatch.setattr(f"{REPOSITORY}.FILE_ACTIVITY_EVENT_SQL", _PAIRED_BEFORE_PAGED_SQL)
    old = await _everything(queries)
    assert new == old
    # The comparison covered real pages: lists that ran over several, and
    # files whose operations failed, ran pending and were never answered.
    assert max(len(pages) for pages in new) > 3
    statuses = {
        operation["status"]
        for pages in new
        for page in pages
        if page is not None and "operations" in page
        for operation in page["operations"]
    }
    assert statuses == {"succeeded", "failed", "pending", "not_recorded"}

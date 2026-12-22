"""Owner-scoped reads behind a conversation's File Activity.

Every statement names the owner: a conversation that is not the caller's, or is deleted, reads
as absent. The scan of the event ledger is bounded in rows, text and wall time, and a capped
read says so on its coverage.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any, override

from cloud_agent.file_activity.aggregate import (
    build_operations_page,
    build_view,
)
from cloud_agent.file_activity.cursor import CursorError, decode_cursor, list_scope
from cloud_agent.file_activity.models import (
    EVENT_PAGE,
    MAX_RECORDED_TEXT,
    MAX_SCAN_EVENTS,
    FileActivityCursor,
    FileActivityView,
    FileOperationsPage,
    OperationsCursor,
)
from cloud_agent.file_activity.scan import ScanResult, scan_operations
from cloud_agent.ports.file_activity import FileActivityQueries
from cloud_agent.storage._sql.file_activity import (
    FILE_ACTIVITY_COVERAGE_SQL,
    FILE_ACTIVITY_CWD_SQL,
    FILE_ACTIVITY_EVENT_SQL,
)
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    import asyncpg

#: Wall time one whole read may take, acquiring a connection included. Each statement's timeout
#: is clipped to the time left.
READ_DEADLINE_S = 8.0
STATEMENT_TIMEOUT_MS = 5_000


def _decoded(row: Any) -> dict[str, Any]:
    payload = load_json(row["payload"])
    return {**dict(row), "payload": payload if isinstance(payload, dict) else {}}


class PostgresFileActivityQueries(FileActivityQueries):
    """A conversation's recorded file operations, read on demand and bounded."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._pool = pool

    async def _owned_thread(self, job_id: str, user_id: str, deadline: float) -> str | None:
        """The caller's conversation holding ``job_id``, resolved under the read's deadline."""
        async with asyncio.timeout_at(deadline), self._pool.acquire() as conn:
            return await conn.fetchval(
                """
                SELECT j.thread_id
                FROM agent_jobs j
                JOIN agent_threads t ON t.id = j.thread_id
                WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
                """,
                job_id,
                user_id,
            )

    async def _scan(
        self,
        conn: Any,
        *,
        thread_id: str,
        user_id: str,
        preview_chars: int,
        deadline: float,
    ) -> ScanResult:
        """Every recorded file operation of the conversation, within the bounds.

        A scan that reaches ``deadline`` keeps the rows already read and is capped.
        """
        rows: list[dict[str, Any]] = []
        # Pages descend from the newest event, so a capped read keeps the recent activity.
        before: int | None = None
        capped = False
        while time.monotonic() < deadline:
            want = min(EVENT_PAGE, MAX_SCAN_EVENTS - len(rows))
            if want <= 0:
                capped = True
                break
            page = await conn.fetch(
                FILE_ACTIVITY_EVENT_SQL,
                thread_id,
                user_id,
                preview_chars,
                before if before is not None else 2**63 - 1,
                want,
            )
            if not page:
                break
            rows.extend(_decoded(row) for row in page)
            before = int(page[-1]["id"])
            if len(page) < want:
                break
            if len(rows) >= MAX_SCAN_EVENTS:
                capped = True
                break
        else:
            capped = True
        rows.reverse()
        scanned = len(rows)
        if rows:
            attempt_ids = sorted({int(row["attempt_id"]) for row in rows})
            cwds = await conn.fetch(FILE_ACTIVITY_CWD_SQL, thread_id, user_id, attempt_ids)
            for row in cwds:
                rows.insert(
                    0,
                    {
                        "event_type": "lifecycle",
                        "attempt_id": int(row["attempt_id"]),
                        "payload": {
                            "id": 0,
                            "attempt_id": int(row["attempt_id"]),
                            "cwd": row["cwd"],
                        },
                    },
                )
        result = scan_operations(rows, thread_id=thread_id)
        # The synthetic cwd rows are read to resolve paths, not scanned events.
        result.events_scanned = scanned
        result.capped = capped
        if time.monotonic() < deadline:
            coverage = await conn.fetchrow(FILE_ACTIVITY_COVERAGE_SQL, thread_id, user_id)
            result.turns = int(coverage["turns"])
            result.attempts = int(coverage["attempts"])
        if not result.turns:
            result.turns = len({str(row["job_id"]) for row in rows if row.get("job_id")})
        if not result.attempts:
            result.attempts = len({int(row["attempt_id"]) for row in rows})
        return result

    async def _read_scoped(
        self, *, thread_id: str, user_id: str, preview_chars: int, deadline: float
    ) -> ScanResult:
        """The scan on its own connection, which a timeout or a disconnect gives back."""
        async with asyncio.timeout_at(deadline):
            async with self._pool.acquire() as conn, conn.transaction():
                left_ms = max(1, int((deadline - time.monotonic()) * 1000))
                timeout_ms = min(STATEMENT_TIMEOUT_MS, left_ms)
                await conn.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
                return await self._scan(
                    conn,
                    thread_id=thread_id,
                    user_id=user_id,
                    preview_chars=preview_chars,
                    deadline=deadline,
                )

    @override
    async def file_activity(
        self,
        *,
        job_id: str,
        user_id: str,
        sort: str,
        filter_key: str,
        q: str,
        cursor: str | None,
        limit: int,
    ) -> FileActivityView | None:
        scope = list_scope(thread=job_id, sort=sort, filter=filter_key, q=q, view="files")
        try:
            parsed = decode_cursor(cursor, FileActivityCursor, scope)
        except CursorError as exc:
            raise ValueError(str(exc)) from exc
        deadline = time.monotonic() + READ_DEADLINE_S
        thread_id = await self._owned_thread(job_id, user_id, deadline)
        if thread_id is None:
            return None
        result = await self._read_scoped(
            thread_id=thread_id,
            user_id=user_id,
            preview_chars=MAX_RECORDED_TEXT,
            deadline=deadline,
        )
        view = build_view(
            thread_id=thread_id,
            operations=result.operations,
            turns=result.turns,
            attempts=result.attempts,
            events_scanned=result.events_scanned,
            capped=result.capped,
            sort=sort,  # type: ignore[arg-type]
            filter_key=filter_key,  # type: ignore[arg-type]
            q=q,
            cursor=parsed,
            limit=limit,
            scope=scope,
        )
        return view

    @override
    async def file_operations(
        self,
        *,
        job_id: str,
        user_id: str,
        path: str,
        cursor: str | None,
        limit: int,
    ) -> FileOperationsPage | None:
        scope = list_scope(thread=job_id, path=path, view="operations")
        try:
            parsed = decode_cursor(cursor, OperationsCursor, scope)
        except CursorError as exc:
            raise ValueError(str(exc)) from exc
        deadline = time.monotonic() + READ_DEADLINE_S
        thread_id = await self._owned_thread(job_id, user_id, deadline)
        if thread_id is None:
            return None
        result = await self._read_scoped(
            thread_id=thread_id,
            user_id=user_id,
            preview_chars=MAX_RECORDED_TEXT,
            deadline=deadline,
        )
        return build_operations_page(
            thread_id=thread_id,
            path=path,
            operations=result.operations,
            cursor=parsed,
            limit=limit,
            scope=scope,
        )

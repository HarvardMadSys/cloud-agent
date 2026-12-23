"""Owner-scoped reads behind a conversation's File Activity.

Every statement names the owner: a conversation that is not the caller's, or is deleted, reads
as absent. The read of the event ledger is bounded in rows, text and wall time, and a capped
read says so on its coverage. Decoding and reducing the rows takes seconds for a long
conversation, so it runs on a thread, after the connection is given back.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any, NamedTuple, override

from cloud_agent.domain.cursors import cursor_scope, decode_cursor
from cloud_agent.file_activity.aggregate import (
    build_operations_page,
    build_view,
)
from cloud_agent.file_activity.models import (
    EVENT_PAGE,
    MAX_RECORDED_TEXT,
    MAX_SCAN_EVENTS,
    FileActivityCoverage,
    FileActivityCursor,
    FileActivityView,
    FileOperationsPage,
    OperationsCursor,
)
from cloud_agent.file_activity.scan import Scan, scan_operations
from cloud_agent.ports.file_activity import FileActivityQueries
from cloud_agent.storage._sql.file_activity import (
    FILE_ACTIVITY_COVERAGE_SQL,
    FILE_ACTIVITY_CWD_SQL,
    FILE_ACTIVITY_EVENT_SQL,
)
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import asyncpg

#: Wall time one whole read may take, acquiring a connection included. Each statement's timeout
#: is clipped to the time left.
READ_DEADLINE_S = 8.0
STATEMENT_TIMEOUT_MS = 5_000


def _decoded(row: Any) -> dict[str, Any]:
    payload = load_json(row["payload"])
    return {**dict(row), "payload": payload if isinstance(payload, dict) else {}}


class RecordedRows(NamedTuple):
    """One bounded read's undecoded rows, in ledger order, and what it covered."""

    #: Each attempt's cwd, read to resolve paths and not a scanned event.
    cwds: Sequence[Mapping[str, Any]]
    events: Sequence[Mapping[str, Any]]
    coverage: FileActivityCoverage

    def scan(self) -> Scan:
        """Decode the rows and reduce them to operations: seconds of CPU, so off the loop."""
        rows: list[dict[str, Any]] = [
            {
                "event_type": "lifecycle",
                "attempt_id": int(row["attempt_id"]),
                "payload": {"id": 0, "attempt_id": int(row["attempt_id"]), "cwd": row["cwd"]},
            }
            for row in self.cwds
        ]
        rows.extend(_decoded(row) for row in self.events)
        return Scan(scan_operations(rows), self.coverage)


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

    async def _read(
        self,
        conn: Any,
        *,
        thread_id: str,
        user_id: str,
        preview_chars: int,
        deadline: float,
    ) -> RecordedRows:
        """Every event of the conversation that may record a file operation, within the bounds.

        A read that reaches ``deadline`` keeps the rows already read and is capped.
        """
        rows: list[Mapping[str, Any]] = []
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
            rows.extend(page)
            before = int(page[-1]["id"])
            if len(page) < want:
                break
            if len(rows) >= MAX_SCAN_EVENTS:
                capped = True
                break
        else:
            capped = True
        rows.reverse()
        cwds: Sequence[Mapping[str, Any]] = ()
        attempt_ids = sorted({int(row["attempt_id"]) for row in rows})
        if rows:
            cwds = await conn.fetch(FILE_ACTIVITY_CWD_SQL, thread_id, user_id, attempt_ids)
        counts = None
        if time.monotonic() < deadline:
            counts = await conn.fetchrow(FILE_ACTIVITY_COVERAGE_SQL, thread_id, user_id)
        coverage = FileActivityCoverage(
            turns=(counts and counts["turns"])
            or len({str(row["job_id"]) for row in rows if row["job_id"]}),
            attempts=(counts and counts["attempts"]) or len(attempt_ids),
            events_scanned=len(rows),
            events_capped=capped,
        )
        return RecordedRows(cwds, rows, coverage)

    async def _read_scoped(
        self, *, thread_id: str, user_id: str, preview_chars: int, deadline: float
    ) -> RecordedRows:
        """The read on its own connection, which a timeout or a disconnect gives back."""
        async with asyncio.timeout_at(deadline):
            async with self._pool.acquire() as conn, conn.transaction():
                left_ms = max(1, int((deadline - time.monotonic()) * 1000))
                timeout_ms = min(STATEMENT_TIMEOUT_MS, left_ms)
                await conn.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
                return await self._read(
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
        scope = cursor_scope(["files", job_id, sort, filter_key, q])
        parsed = decode_cursor(cursor, FileActivityCursor, scope)
        deadline = time.monotonic() + READ_DEADLINE_S
        thread_id = await self._owned_thread(job_id, user_id, deadline)
        if thread_id is None:
            return None
        recorded = await self._read_scoped(
            thread_id=thread_id,
            user_id=user_id,
            preview_chars=MAX_RECORDED_TEXT,
            deadline=deadline,
        )

        def build() -> FileActivityView:
            scan = recorded.scan()
            return build_view(
                operations=scan.operations,
                coverage=scan.coverage,
                sort=sort,  # type: ignore[arg-type]
                filter_key=filter_key,  # type: ignore[arg-type]
                q=q,
                cursor=parsed,
                limit=limit,
                scope=scope,
            )

        return await asyncio.to_thread(build)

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
        scope = cursor_scope(["file-operations", job_id, path])
        parsed = decode_cursor(cursor, OperationsCursor, scope)
        deadline = time.monotonic() + READ_DEADLINE_S
        thread_id = await self._owned_thread(job_id, user_id, deadline)
        if thread_id is None:
            return None
        recorded = await self._read_scoped(
            thread_id=thread_id,
            user_id=user_id,
            preview_chars=MAX_RECORDED_TEXT,
            deadline=deadline,
        )

        def build() -> FileOperationsPage:
            return build_operations_page(
                path=path,
                operations=recorded.scan().operations,
                cursor=parsed,
                limit=limit,
                scope=scope,
            )

        return await asyncio.to_thread(build)

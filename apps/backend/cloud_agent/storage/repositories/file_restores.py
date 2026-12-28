"""PostgreSQL implementation of the file restore port.

A finished restore and the ``incident.files_restored`` row that tells the sandbox's agents of it
commit together, so each of them is told once, in its next prompt, as of any sandbox incident. A
request comes with a row of its own, which counts while the restore is unfinished: whatever stops
this process meanwhile, the agents learn that the files may have changed.
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any, cast, override

from cloud_agent.ports.file_restores import (
    NOT_DONE,
    UNKNOWN,
    AskedRestores,
    BegunRestore,
    FileRestoreRepository,
    FileRestoreRow,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.sandbox_incidents import FILES_RESTORED_KIND

if TYPE_CHECKING:
    from collections.abc import Mapping

    import asyncpg

#: Paths of a restore that an agent's note names.
_TOLD_PATHS = 10

_READ_SQL = """
SELECT r.id, r.sandbox_id, r.thread_id, r.job_id, j.turn_no, r.reverses, r.point,
       r.before_point, r.result, r.requested_at, r.finished_at
FROM agent_file_restores r
JOIN agent_jobs j ON j.id = r.job_id
"""

#: ``requested_at`` as :func:`.ports.file_restores.asked_at` counts it.
_ASKED_AT_SQL = "(EXTRACT(EPOCH FROM r.requested_at) * 1000000)::bigint"

_TELL_SQL = f"""
INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source, details)
SELECT g.id, g.generation, 'incident.{FILES_RESTORED_KIND}', 'system',
       jsonb_build_object(
           'incident_id', '{FILES_RESTORED_KIND}:' || $2::text,
           'scope', 'sandbox',
           'observed_at', to_char(r.requested_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US+00:00')
       ) || $3::jsonb
FROM agent_file_restores r JOIN agent_sandboxes g ON g.id = r.sandbox_id
WHERE r.id = $1
ON CONFLICT (sandbox_id, (details->>'incident_id'))
    WHERE starts_with(event_type, 'incident.') DO NOTHING
"""


_OUTDATED_SQL = """
SELECT r.finished_at IS NULL AND (
    EXISTS (
        SELECT FROM agent_file_restores later
        WHERE later.sandbox_id = r.sandbox_id AND later.requested_at > r.requested_at
    )
    -- By its attempts: a turn that waited is older than what it did, and a fork's copies did nothing.
    OR EXISTS (
        SELECT FROM agent_thread_sandbox_memberships m
        JOIN agent_attempts a ON a.thread_id = m.thread_id
        WHERE m.sandbox_id = r.sandbox_id AND a.started_at > r.requested_at
    )
)
FROM agent_file_restores r WHERE r.id = $1
"""


async def _tell(conn: Any, restore_id: str, note_id: str, details: Mapping[str, Any]) -> None:
    """Once per ``note_id``, as of when the restore was asked for."""
    await conn.execute(_TELL_SQL, restore_id, note_id, json.dumps(details))


def _row(record: Any) -> FileRestoreRow:
    result = record["result"]
    return cast(
        "FileRestoreRow",
        {**dict(record), "result": None if result is None else load_json(result)},
    )


def _changed(result: Mapping[str, Any]) -> dict[str, Any]:
    """What an agent is told of a restore: how many files changed, and some of their paths."""
    if result.get("error"):
        return {"outcome": "partial"}
    parts = [result.get(what) or {} for what in ("changes", "returns", "goes")]
    paths = [str(path) for part in parts for path in part.get("paths") or []]
    return {
        "files": sum(int(part.get("count") or 0) for part in parts),
        "paths": paths[:_TOLD_PATHS],
    }


class PostgresFileRestoreRepository(FileRestoreRepository):
    """Restores, one row per request."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the caller's pool."""
        self._pool = pool

    @override
    async def begin(
        self,
        *,
        restore_id: str,
        sandbox_id: str,
        thread_id: str,
        job_id: str,
        reverses: str | None,
        point: str,
    ) -> BegunRestore:
        async with self._pool.acquire() as conn, conn.transaction():
            asks = await conn.fetchval(
                """
                INSERT INTO agent_file_restores
                    (id, sandbox_id, thread_id, job_id, reverses, point)
                VALUES ($1, $2, $3, $4, $5, $6)
                ON CONFLICT (id) DO UPDATE SET asks = agent_file_restores.asks + 1
                RETURNING asks
                """,
                restore_id,
                sandbox_id,
                thread_id,
                job_id,
                reverses,
                point,
            )
            if asks == 1:
                await _tell(
                    conn,
                    restore_id,
                    f"{restore_id}:{uuid.uuid4().hex}",
                    {"outcome": "unknown", "restore_id": restore_id},
                )
            outdated = asks > 1 and await conn.fetchval(_OUTDATED_SQL, restore_id)
            row = await conn.fetchrow(f"{_READ_SQL} WHERE r.id = $1", restore_id)
        return BegunRestore(_row(row), bool(outdated))

    @override
    async def asked_so_far(self, *, sandbox_id: str) -> AskedRestores:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT (EXTRACT(EPOCH FROM now()) * 1000000)::bigint AS until,
                       EXISTS (
                           SELECT FROM agent_file_restores
                           WHERE sandbox_id = $1 AND finished_at IS NULL
                       ) AS unanswered
                """,
                sandbox_id,
            )
        return AskedRestores(row["until"], row["unanswered"])

    @override
    async def close_unanswered(self, *, thread_id: str, since: int, until: int) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                f"""
                UPDATE agent_file_restores r
                SET finished_at = clock_timestamp(), result = jsonb_build_object(
                    'error', CASE WHEN {_ASKED_AT_SQL} > $2 THEN $4::text ELSE $5::text END
                )
                FROM agent_thread_sandbox_memberships m
                WHERE m.thread_id = $1 AND m.sandbox_id = r.sandbox_id AND r.finished_at IS NULL
                  AND {_ASKED_AT_SQL} <= $3
                """,
                thread_id,
                since,
                until,
                NOT_DONE,
                UNKNOWN,
            )

    @override
    async def drop(self, *, restore_id: str) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "UPDATE agent_file_restores SET asks = asks - 1 "
                "WHERE id = $1 AND finished_at IS NULL",
                restore_id,
            )
            await conn.execute(
                "DELETE FROM agent_file_restores "
                "WHERE id = $1 AND finished_at IS NULL AND asks = 0",
                restore_id,
            )

    @override
    async def finish(
        self,
        *,
        restore_id: str,
        thread_id: str,
        before_point: str | None,
        result: Mapping[str, Any],
        told: bool,
    ) -> FileRestoreRow | None:
        async with self._pool.acquire() as conn, conn.transaction():
            finished = await conn.fetchval(
                """
                UPDATE agent_file_restores r
                SET before_point = $3, result = $4::jsonb, finished_at = clock_timestamp()
                FROM agent_thread_sandbox_memberships m
                WHERE r.id = $1 AND r.finished_at IS NULL
                  AND m.thread_id = $2 AND m.sandbox_id = r.sandbox_id
                RETURNING r.id
                """,
                restore_id,
                thread_id,
                before_point,
                json.dumps(result),
            )
            if finished is not None and told:
                await _tell(conn, restore_id, restore_id, _changed(result))
            row = await conn.fetchrow(
                f"""
                {_READ_SQL}
                JOIN agent_thread_sandbox_memberships m ON m.sandbox_id = r.sandbox_id
                WHERE r.id = $1 AND m.thread_id = $2
                """,
                restore_id,
                thread_id,
            )
        return None if row is None else _row(row)

    @override
    async def get(self, *, restore_id: str, sandbox_id: str) -> FileRestoreRow | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"{_READ_SQL} WHERE r.id = $1 AND r.sandbox_id = $2", restore_id, sandbox_id
            )
        return None if row is None else _row(row)

    @override
    async def newest(self, *, sandbox_id: str, limit: int) -> list[FileRestoreRow]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_READ_SQL} WHERE r.sandbox_id = $1 AND r.result->>'error' IS DISTINCT FROM $3 "
                "ORDER BY r.requested_at DESC, r.id LIMIT $2",
                sandbox_id,
                limit,
                NOT_DONE,
            )
        return [_row(row) for row in rows]

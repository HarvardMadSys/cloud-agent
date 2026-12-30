"""The restores of a sandbox's files that its owner asked for.

A finished restore and the ``incident.files_restored`` row that tells the sandbox's agents of it
commit together, so each of them is told once, in its next prompt, as of any sandbox incident. A
request comes with a row of its own, which counts while the restore is unfinished: whatever stops
this process meanwhile, the agents learn that the files may have changed.
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any, cast

from cloud_agent.domain.file_restores import (
    NOT_DONE,
    UNKNOWN,
    AskedRestores,
    BegunRestore,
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

#: ``requested_at`` as :func:`.domain.file_restores.asked_at` counts it.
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


class PostgresFileRestoreRepository:
    """Record restores, one row per request, and let every agent that shares the files know."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the caller's pool."""
        self._pool = pool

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
        """Record a request before the server is asked, once per ``restore_id``."""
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

    async def asked_so_far(self, *, sandbox_id: str) -> AskedRestores:
        """The restores of a sandbox's files asked for until now."""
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

    async def close_unanswered(self, *, thread_id: str, since: int, until: int) -> None:
        """Give up on the restores without an end that were asked for up to ``until``.

        Their host refuses them from now on, so a repeat is refused too. It did none of those asked
        for after ``since``, which are listed no longer. What came of an earlier one stays
        unknown.
        """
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

    async def drop(self, *, restore_id: str) -> None:
        """Forget a request that changed nothing.

        One that ended stays, and so does one that was sent more often than it was forgotten:
        another of those requests may have done it.
        """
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

    async def finish(
        self,
        *,
        restore_id: str,
        thread_id: str,
        before_point: str | None,
        result: Mapping[str, Any],
        told: bool,
    ) -> FileRestoreRow | None:
        """Record what a restore of the sandbox that ``thread_id`` uses did.

        ``None`` for one that is not of this sandbox, or was dropped meanwhile.

        A repeat changes nothing. With ``told``, each conversation of the sandbox is told in its
        next prompt. A result with an ``error`` is one that stopped half way.
        """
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

    async def get(self, *, restore_id: str, sandbox_id: str) -> FileRestoreRow | None:
        """One restore of this sandbox."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"{_READ_SQL} WHERE r.id = $1 AND r.sandbox_id = $2", restore_id, sandbox_id
            )
        return None if row is None else _row(row)

    async def newest(self, *, sandbox_id: str, limit: int) -> list[FileRestoreRow]:
        """The sandbox's restores, newest first."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_READ_SQL} WHERE r.sandbox_id = $1 AND r.result->>'error' IS DISTINCT FROM $3 "
                "ORDER BY r.requested_at DESC, r.id LIMIT $2",
                sandbox_id,
                limit,
                NOT_DONE,
            )
        return [_row(row) for row in rows]

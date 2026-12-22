"""Postgres persistence for per-task uploaded files."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.attachments.models import (
    AttachmentError,
    AttachmentLeaseLost,
    attachment_max_file_bytes,
    attachment_max_files,
    attachment_max_total_bytes,
    attachment_max_user_bytes,
    attachment_size_label,
    current_uploads,
)
from cloud_agent.ports.attachments import AttachmentRepository
from cloud_agent.storage._sql.fences import leased_attempt_sql

if TYPE_CHECKING:
    import asyncpg

#: Columns that describe an upload without carrying its bytes. Reads that only
#: need the manifest must never pull `content` — a listing of fifty files would
#: otherwise move 20 MB to answer a question about names and sizes.
_META = (
    "id, user_id, job_id, thread_id, path, content_type, "
    "octet_length(content) AS size_bytes, created_at"
)

# A LEFT JOIN below retains one authorization sentinel for a live attempt
# whose conversation has no uploads (or does not contain the requested id).
# Keeping the fence and the bytes in one statement prevents a stale worker
# from racing a separate authorization lookup and reading a later snapshot.
_WORKER_FENCE = """
    FROM agent_jobs j
    JOIN agent_attempts a ON a.id = j.current_attempt_id AND a.job_id = j.id
    JOIN agent_runner_hosts h ON h.host = a.host_id
    LEFT JOIN agent_job_attachments u ON u.thread_id = j.thread_id
"""
_WORKER_AUTHORIZATION = f"""
    WHERE j.id = $1 AND {leased_attempt_sql("$2", "$3")}
      AND j.state = 'running'
      AND h.credential_hash IS NOT NULL AND h.status <> 'disabled'
"""


class PostgresAttachmentRepository(AttachmentRepository):
    """Serialize one owner's staging quota and bind uploads to their turn."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the control plane's connection pool."""
        self._pool = pool

    @staticmethod
    async def _lock_uploads(conn: Any, user_id: str) -> None:
        """Serialize quota checks, including a user's first upload."""
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('agent-uploads:' || $1, 0))",
            user_id,
        )

    @override
    async def create_attachment(
        self, *, user_id: str, path: str, content: bytes, content_type: str
    ) -> dict[str, Any]:
        if not content:
            raise AttachmentError("An uploaded file cannot be empty.")
        max_file_bytes = attachment_max_file_bytes()
        max_files = attachment_max_files()
        max_total_bytes = attachment_max_total_bytes()
        max_user_bytes = attachment_max_user_bytes()
        if len(content) > max_file_bytes:
            raise AttachmentError(
                f"Each file must be {attachment_size_label(max_file_bytes)} or smaller."
            )
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_uploads(conn, user_id)
            # The staging quota counts what is staged, not what is attached: a
            # claimed upload belongs to a turn that already exists and is
            # bounded by that turn's own selection check. What the owner keeps
            # altogether is bounded too, because attached bytes stay until the
            # conversation is deleted — every row starts here, under this lock.
            stored = await conn.fetchrow(
                "SELECT count(*) FILTER (WHERE job_id IS NULL) AS files, "
                "COALESCE(sum(octet_length(content)) FILTER (WHERE job_id IS NULL), 0) "
                "AS bytes, COALESCE(sum(octet_length(content)), 0) AS kept "
                "FROM agent_job_attachments WHERE user_id = $1",
                user_id,
            )
            if int(stored["files"]) >= max_files:
                raise AttachmentError(f"Attach at most {max_files} files.")
            if int(stored["bytes"]) + len(content) > max_total_bytes:
                raise AttachmentError(
                    "Attached files must total no more than "
                    f"{attachment_size_label(max_total_bytes)}."
                )
            if int(stored["kept"]) + len(content) > max_user_bytes:
                raise AttachmentError(
                    "The files kept in your conversations must total no more than "
                    f"{attachment_size_label(max_user_bytes)}. Delete conversations you "
                    "no longer need to attach more."
                )
            row = await conn.fetchrow(
                f"""
                INSERT INTO agent_job_attachments (user_id, path, content, content_type)
                VALUES ($1, $2, $3, $4)
                RETURNING {_META}
                """,
                user_id,
                path,
                content,
                content_type,
            )
        return dict(row)

    @override
    async def select_attachments(
        self, *, user_id: str, attachment_ids: list[int]
    ) -> list[dict[str, Any]]:
        if not attachment_ids:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {_META} FROM agent_job_attachments "
                "WHERE user_id = $1 AND job_id IS NULL AND id = ANY($2::bigint[])",
                user_id,
                attachment_ids,
            )
        return [dict(row) for row in rows]

    @override
    async def delete_attachment(self, *, user_id: str, attachment_id: int) -> bool:
        async with self._pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM agent_job_attachments "
                "WHERE id = $1 AND user_id = $2 AND job_id IS NULL "
                "AND pending_message_id IS NULL",
                attachment_id,
                user_id,
            )
        return result.endswith(" 1")

    @override
    async def count_thread_attachments(self, *, thread_id: str) -> int:
        async with self._pool.acquire() as conn:
            total = await conn.fetchval(
                "SELECT count(*) FROM agent_job_attachments WHERE thread_id = $1",
                thread_id,
            )
        return int(total or 0)

    @override
    async def list_worker_attachments(
        self, *, job_id: str, attempt_id: int, lease_generation: int
    ) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT u.id, u.user_id, u.job_id, u.thread_id, u.path, u.content_type, "
                "octet_length(u.content) AS size_bytes, u.created_at "
                + _WORKER_FENCE
                + " LEFT JOIN agent_jobs turn ON turn.id = u.job_id "
                + _WORKER_AUTHORIZATION
                + " ORDER BY turn.turn_no, u.id",
                job_id,
                attempt_id,
                lease_generation,
            )
        if not rows:
            raise AttachmentLeaseLost
        return current_uploads([dict(row) for row in rows if row["id"] is not None])

    @override
    async def read_worker_attachment(
        self, *, job_id: str, attempt_id: int, lease_generation: int, attachment_id: int
    ) -> tuple[str, bytes, str] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT u.id, u.path, u.content, u.content_type "
                + _WORKER_FENCE
                + " AND u.id = $4 "
                + _WORKER_AUTHORIZATION,
                job_id,
                attempt_id,
                lease_generation,
                attachment_id,
            )
        if row is None:
            raise AttachmentLeaseLost
        if row["id"] is None:
            return None
        return str(row["path"]), bytes(row["content"]), str(row["content_type"])

    @override
    async def purge_stale_staged(self, *, older_than_hours: int) -> int:
        async with self._pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM agent_job_attachments WHERE job_id IS NULL "
                "AND pending_message_id IS NULL "
                f"AND created_at < NOW() - INTERVAL '{int(older_than_hours)} hours'",
            )
        return int(result.rsplit(" ", 1)[-1] or 0)

"""Postgres storage for durable memories."""

from __future__ import annotations

from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from cloud_agent.domain.projects import ProjectNotFound
from cloud_agent.logging_utils import get_logger
from cloud_agent.memory.agent_memory import (
    ACTIVE_LIMIT,
    ARCHIVE_RETENTION_DAYS,
    PENDING_LIMIT,
    AgentMemoryConflict,
    AgentMemoryDisabled,
    AgentMemoryExists,
    AgentMemoryFull,
    AgentMemoryNotFound,
    AgentMemoryScopeView,
    AgentMemoryTaskEnded,
    AgentMemoryView,
    describe,
    memory_key,
    normalize_memory,
)
from cloud_agent.memory.native_memory import IMPORT_RECORD_LIMIT, native_memory_digest
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.mcp_residency import lock_mcp_residency

if TYPE_CHECKING:
    from collections.abc import Mapping

    import asyncpg

    from cloud_agent.domain.agent_memory import MemoryTask, NativeMemory

_COLUMNS = (
    "id, repo, project_id, content, description, status, origin, source_job_ids, version, "
    "created_at, updated_at, last_used_at, archived_at"
)
_LEGACY_COLUMNS = (
    "id, repo, NULL::text AS project_id, content, description, status, origin, source_job_ids, "
    "version, created_at, updated_at, last_used_at, archived_at"
)
_PURGE_BATCH_SIZE = 500
_PURGE_MAX_BATCHES = 10
logger = get_logger(__name__)


def _scope_keys(repo: str | None, project_id: str | None = None) -> tuple[str, str]:
    if repo and project_id:
        raise ValueError("repo and project_id cannot both be set")
    return repo or "", project_id or ""


async def _has_project_column(conn: Any) -> bool:
    """Return True when ``0186_project_env_and_memory`` is applied on ``conn``."""
    return bool(
        await conn.fetchval(
            "SELECT EXISTS ("
            "SELECT 1 FROM pg_attribute "
            "WHERE attrelid = 'agent_memories'::regclass "
            "AND attname = 'project_id' AND NOT attisdropped"
            ")"
        )
    )


def _archive_page_sql(
    *, has_cursor: bool, by_project: bool = False, has_project_col: bool = True
) -> str:
    """Keep the cursor as an index bound even for generic prepared plans."""
    cols = _COLUMNS if has_project_col else _LEGACY_COLUMNS
    cursor = "AND (archived_at,id) < ($3,$4) " if has_cursor else ""
    if by_project:
        scope = "project_id=$2"
    elif has_project_col:
        scope = "COALESCE(repo, '')=$2 AND project_id IS NULL"
    else:
        scope = "COALESCE(repo, '')=$2"
    return (
        f"SELECT {cols} FROM agent_memories "
        f"WHERE user_id=$1 AND {scope} AND status='archived' "
        f"{cursor}ORDER BY archived_at DESC,id DESC LIMIT 51"
    )


def _memory(row: Mapping[str, Any]) -> AgentMemoryView:
    return AgentMemoryView.model_validate(
        {**dict(row), "source_job_ids": list(row["source_job_ids"])}
    )


def _view(row: Mapping[str, Any]) -> dict[str, Any]:
    return _memory(row).model_dump(mode="json")


async def _lock(conn: Any, user_id: str) -> None:
    """Serialize one owner's memory writes, including limit checks."""
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended('agent-memory:' || $1, 0))", user_id
    )


async def _require_project(conn: Any, user_id: str, project_id: str | None) -> None:
    """Refuse a project scope that is not one of the owner's own, or that they deleted.

    The project stays locked until the write commits, so it cannot be deleted in between.
    """
    if project_id and not await conn.fetchval(
        "SELECT TRUE FROM agent_projects "
        "WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL FOR SHARE",
        project_id,
        user_id,
    ):
        raise ProjectNotFound("Project not found.")


async def _enabled(
    conn: Any,
    user_id: str,
    repo: str | None,
    project_id: str | None = None,
    *,
    has_project_col: bool = True,
) -> bool:
    """Read the scope's switch; memory is on until its owner turns it off."""
    r_key, p_key = _scope_keys(repo, project_id)
    if not has_project_col:
        enabled = await conn.fetchval(
            "SELECT enabled FROM agent_memory_settings WHERE user_id = $1 AND repo = $2",
            user_id,
            r_key,
        )
        return enabled is not False
    enabled = await conn.fetchval(
        "SELECT enabled FROM agent_memory_settings "
        "WHERE user_id = $1 AND repo = $2 AND project_id = $3",
        user_id,
        r_key,
        p_key,
    )
    return enabled is not False


async def _imports_notes(
    conn: Any,
    user_id: str,
    repo: str | None,
    project_id: str | None = None,
    *,
    has_project_col: bool = True,
) -> bool:
    """Whether the repository or project takes its sandboxes' notes: on until turned off."""
    r_key, p_key = _scope_keys(repo, project_id)
    if not r_key and not p_key:
        return False
    if not has_project_col:
        native_import = await conn.fetchval(
            "SELECT native_import FROM agent_memory_settings WHERE user_id = $1 AND repo = $2",
            user_id,
            r_key,
        )
        return native_import is not False
    native_import = await conn.fetchval(
        "SELECT native_import FROM agent_memory_settings "
        "WHERE user_id = $1 AND repo = $2 AND project_id = $3",
        user_id,
        r_key,
        p_key,
    )
    return native_import is not False


async def _active(
    conn: Any, user_id: str, repo: str | None, project_id: str | None = None
) -> list[asyncpg.Record]:
    r_key, p_key = _scope_keys(repo, project_id)
    return await conn.fetch(
        f"SELECT {_COLUMNS} FROM agent_memories "
        "WHERE user_id = $1 AND COALESCE(repo, '') = $2 AND COALESCE(project_id, '') = $3 "
        "AND status = 'active' "
        "ORDER BY created_at DESC, id",
        user_id,
        r_key,
        p_key,
    )


async def _pending(
    conn: Any,
    user_id: str,
    repo: str | None,
    project_id: str | None = None,
    *,
    has_project_col: bool = True,
) -> list[asyncpg.Record]:
    """The repository's or project's imported memories that wait for owner approval."""
    r_key, p_key = _scope_keys(repo, project_id)
    if not r_key and not p_key:
        return []
    if not has_project_col:
        return await conn.fetch(
            f"SELECT {_LEGACY_COLUMNS} FROM agent_memories "
            "WHERE user_id = $1 AND COALESCE(repo, '') = $2 AND status = 'pending' "
            "ORDER BY created_at DESC, id",
            user_id,
            r_key,
        )
    return await conn.fetch(
        f"SELECT {_COLUMNS} FROM agent_memories "
        "WHERE user_id = $1 AND COALESCE(repo, '') = $2 AND COALESCE(project_id, '') = $3 "
        "AND status = 'pending' "
        "ORDER BY created_at DESC, id",
        user_id,
        r_key,
        p_key,
    )


def _refuse_repeat(active: list[Any], content: str, *besides: str | None) -> None:
    """Refuse ``content`` that an active memory other than ``besides`` already holds."""
    key = memory_key(content)
    if any(row["id"] not in besides and memory_key(row["content"]) == key for row in active):
        raise AgentMemoryExists


async def _make_room(
    conn: Any,
    user_id: str,
    repo: str | None,
    active: list[Any],
    *,
    project_id: str | None = None,
) -> None:
    """Archive one automatic memory when the scope is full, or refuse with ``AgentMemoryFull``."""
    if len(active) < ACTIVE_LIMIT:
        return
    r_key, p_key = _scope_keys(repo, project_id)
    archived = await conn.fetchval(
        """
        UPDATE agent_memories
        SET status = 'archived', archived_at = clock_timestamp(),
            updated_at = clock_timestamp(), version = version + 1
        WHERE id = (
            SELECT id FROM agent_memories
            WHERE user_id = $1 AND COALESCE(repo, '') = $2 AND COALESCE(project_id, '') = $3
              AND status = 'active' AND origin IN ('agent', 'native')
            ORDER BY origin = 'native' DESC, COALESCE(last_used_at, updated_at), created_at, id
            LIMIT 1
        )
        RETURNING id
        """,
        user_id,
        r_key,
        p_key,
    )
    if archived is None:
        raise AgentMemoryFull


async def _insert(
    conn: Any,
    user_id: str,
    repo: str | None,
    content: str,
    *,
    project_id: str | None = None,
    origin: str,
    source_job_ids: list[str],
    status: str = "active",
) -> asyncpg.Record:
    _scope_keys(repo, project_id)
    return await conn.fetchrow(
        f"""
        INSERT INTO agent_memories
            (id, user_id, repo, project_id, content, description, origin, source_job_ids, status)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8::text[], $9)
        RETURNING {_COLUMNS}
        """,
        uuid4().hex,
        user_id,
        repo or None,
        project_id or None,
        content,
        describe(content),
        origin,
        source_job_ids,
        status,
    )


async def _live_task_scope(conn: Any, task: MemoryTask) -> tuple[str | None, str | None]:
    """The ``(repo, project_id)`` of a task whose attempt is still the running one."""
    row = await conn.fetchrow(
        f"""
        SELECT NULLIF(t.repo, '') AS repo, NULLIF(t.project_id, '') AS project_id
        FROM agent_attempts a
        JOIN agent_jobs j ON j.id = a.job_id
        JOIN agent_threads t ON t.id = j.thread_id AND t.user_id = j.user_id
        WHERE {leased_attempt_sql("$3", "$4")}
          AND j.id = $2
          AND j.user_id = $1
          AND j.current_attempt_id = a.id
          AND j.state = 'running'
          AND NOT j.cancel_requested
          AND t.deleted_at IS NULL
          AND {LIVE_ATTEMPT_HOST}
        FOR SHARE OF a, j
        """,
        task.user_id,
        task.job_id,
        task.attempt_id,
        task.lease_generation,
    )
    if row is None or not await lock_mcp_residency(
        conn,
        job_id=task.job_id,
        attempt_id=task.attempt_id,
        generation=task.residency_generation,
    ):
        raise AgentMemoryTaskEnded("This task is no longer running.")
    return row["repo"], row["project_id"]


async def _add_source(conn: Any, memory_id: str, job_id: str) -> asyncpg.Record:
    return await conn.fetchrow(
        f"""
        UPDATE agent_memories
        SET source_job_ids = CASE WHEN $2::text = ANY(source_job_ids) THEN source_job_ids
                                  ELSE array_append(source_job_ids, $2::text) END
        WHERE id = $1
        RETURNING {_COLUMNS}
        """,
        memory_id,
        job_id,
    )


async def _archive(conn: Any, memory_id: str, *, superseded_by: str | None) -> asyncpg.Record:
    return await conn.fetchrow(
        f"""
        UPDATE agent_memories
        SET status = 'archived', archived_at = clock_timestamp(), superseded_by = $2,
            updated_at = clock_timestamp(), version = version + 1
        WHERE id = $1
        RETURNING {_COLUMNS}
        """,
        memory_id,
        superseded_by,
    )


async def _leased_job(
    conn: Any, user_id: str, job_id: str, attempt_id: int, lease_generation: int
) -> asyncpg.Record | None:
    """The job's scope, agent and whether it was stopped, while its attempt's lease lives."""
    return await conn.fetchrow(
        f"""
        SELECT NULLIF(t.repo, '') AS repo, NULLIF(t.project_id, '') AS project_id, j.runtime,
               j.cancel_requested OR t.deleted_at IS NOT NULL AS stopped
        FROM agent_attempts a
        JOIN agent_jobs j ON j.id = a.job_id
        JOIN agent_threads t ON t.id = j.thread_id AND t.user_id = j.user_id
        WHERE {leased_attempt_sql("$3", "$4")}
          AND j.id = $2
          AND j.user_id = $1
          AND j.current_attempt_id = a.id
          AND j.state = 'running'
          AND {LIVE_ATTEMPT_HOST}
        FOR SHARE OF a, j
        """,
        user_id,
        job_id,
        attempt_id,
        lease_generation,
    )


async def _import_records(
    conn: Any,
    user_id: str,
    repo: str | None,
    digests: list[str],
    *,
    project_id: str | None = None,
) -> dict[str, str | None]:
    """Which of these texts the scope imported before, each with the memory it became."""
    r_key, p_key = _scope_keys(repo, project_id)
    rows = await conn.fetch(
        """
        UPDATE agent_native_memory_imports SET seen_at = clock_timestamp()
        WHERE user_id = $1 AND repo = $2 AND project_id = $3 AND content_digest = ANY($4::text[])
        RETURNING content_digest, memory_id
        """,
        user_id,
        r_key,
        p_key,
        digests,
    )
    return {row["content_digest"]: row["memory_id"] for row in rows}


async def _previous_native(
    conn: Any,
    user_id: str,
    repo: str | None,
    memory: NativeMemory,
    *,
    project_id: str | None = None,
) -> asyncpg.Record | None:
    """The active or pending imported memory the note's last import under its name became."""
    r_key, p_key = _scope_keys(repo, project_id)
    return await conn.fetchrow(
        """
        SELECT m.id, m.status
        FROM agent_native_memory_imports i
        JOIN agent_memories m ON m.id = i.memory_id
        WHERE i.user_id = $1 AND i.repo = $2 AND i.project_id = $3
          AND i.runtime = $4 AND i.name = $5
          AND m.user_id = $1 AND COALESCE(m.repo, '') = $2 AND COALESCE(m.project_id, '') = $3
          AND m.status IN ('active', 'pending') AND m.origin = 'native'
        ORDER BY i.imported_at DESC, i.content_digest
        LIMIT 1
        """,
        user_id,
        r_key,
        p_key,
        memory.runtime,
        memory.name,
    )


async def _approved_earlier_version(conn: Any, user_id: str, memory_id: str) -> str | None:
    """The active imported memory an earlier import of the same note became, if any."""
    return await conn.fetchval(
        """
        SELECT m.id
        FROM agent_native_memory_imports mine
        JOIN agent_native_memory_imports i
          ON i.user_id = mine.user_id AND i.repo = mine.repo AND i.project_id = mine.project_id
         AND i.runtime = mine.runtime AND i.name = mine.name
        JOIN agent_memories m ON m.id = i.memory_id
        WHERE mine.user_id = $1 AND mine.memory_id = $2
          AND m.id <> $2 AND m.user_id = $1
          AND COALESCE(m.repo, '') = mine.repo AND COALESCE(m.project_id, '') = mine.project_id
          AND m.status = 'active' AND m.origin = 'native'
        ORDER BY i.imported_at DESC, i.content_digest
        LIMIT 1
        """,
        user_id,
        memory_id,
    )


async def _record_import(
    conn: Any,
    user_id: str,
    repo: str | None,
    digest: str,
    memory: NativeMemory,
    memory_id: str,
    *,
    project_id: str | None = None,
) -> None:
    r_key, p_key = _scope_keys(repo, project_id)
    await conn.execute(
        """
        INSERT INTO agent_native_memory_imports
            (user_id, repo, project_id, content_digest, runtime, name, memory_id, imported_at, seen_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, clock_timestamp(), clock_timestamp())
        ON CONFLICT (user_id, repo, project_id, content_digest) DO NOTHING
        """,
        user_id,
        r_key,
        p_key,
        digest,
        memory.runtime,
        memory.name,
        memory_id,
    )


async def _trim_imports(
    conn: Any, user_id: str, repo: str | None, *, project_id: str | None = None
) -> None:
    """Keep the import records the repository's or project's sandboxes sent most recently."""
    r_key, p_key = _scope_keys(repo, project_id)
    await conn.execute(
        """
        DELETE FROM agent_native_memory_imports
        WHERE user_id = $1 AND repo = $2 AND project_id = $3 AND content_digest IN (
            SELECT content_digest FROM agent_native_memory_imports
            WHERE user_id = $1 AND repo = $2 AND project_id = $3
            ORDER BY seen_at DESC, content_digest DESC
            OFFSET $4
        )
        """,
        user_id,
        r_key,
        p_key,
        IMPORT_RECORD_LIMIT,
    )


async def _import_native(
    conn: Any,
    user_id: str,
    repo: str | None,
    job_id: str,
    memories: list[NativeMemory],
    *,
    project_id: str | None = None,
) -> dict[str, int]:
    """Hold each memory not imported before for its owner's approval; the counts by outcome."""
    counts = dict.fromkeys(("imported", "replaced", "linked", "known", "full"), 0)
    digests = [native_memory_digest(memory.content) for memory in memories]
    known = await _import_records(conn, user_id, repo, digests, project_id=project_id)
    keep = {memory_id for memory_id in known.values() if memory_id is not None}
    for memory, digest in zip(memories, digests, strict=True):
        if digest in known:
            counts["known"] += 1
            continue
        pending = await _pending(conn, user_id, repo, project_id)
        scope = [*await _active(conn, user_id, repo, project_id), *pending]
        key = memory_key(memory.content)
        previous = await _previous_native(conn, user_id, repo, memory, project_id=project_id)
        replaced = (
            previous["id"]
            if previous is not None
            and previous["status"] == "pending"
            and previous["id"] not in keep
            else None
        )
        match = next((row for row in scope if memory_key(row["content"]) == key), None)
        if match is not None:
            memory_id, outcome = (await _add_source(conn, match["id"], job_id))["id"], "linked"
        elif replaced is None and len(pending) >= PENDING_LIMIT:
            counts["full"] += 1
            continue
        else:
            row = await _insert(
                conn,
                user_id,
                repo,
                memory.content,
                project_id=project_id,
                origin="native",
                source_job_ids=[job_id],
                status="pending",
            )
            memory_id, outcome = row["id"], "imported" if replaced is None else "replaced"
        if replaced is not None and replaced != memory_id:
            await conn.execute("DELETE FROM agent_memories WHERE id = $1", replaced)
        await _record_import(conn, user_id, repo, digest, memory, memory_id, project_id=project_id)
        known[digest] = memory_id
        keep.add(memory_id)
        counts[outcome] += 1
    if counts["imported"] + counts["replaced"] + counts["linked"]:
        await _trim_imports(conn, user_id, repo, project_id=project_id)
    return counts


class PostgresAgentMemoryRepository:
    """One row per memory, scoped to its owner and optional repository.

    Every write holds its owner's lock.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._pool = pool

    async def list_memories(
        self,
        user_id: str,
        repo: str | None,
        *,
        project_id: str | None = None,
        archive_cursor: str | None = None,
    ) -> dict[str, Any]:
        """Read one scope's active memories, at most 50 archives newest first, and its enabled setting."""
        r_key, p_key = _scope_keys(repo, project_id)
        before = None
        before_id = ""
        if archive_cursor is not None:
            timestamp, separator, before_id = archive_cursor.partition("|")
            before = datetime.fromisoformat(timestamp)
            if not separator or not before.tzinfo or not before_id or len(before_id) > 128:
                raise ValueError("Invalid archive cursor")
            try:
                before = before.astimezone(UTC)
            except OverflowError:
                raise ValueError("Invalid archive cursor") from None
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            has_proj = await _has_project_column(conn)
            if has_proj:
                active = await conn.fetch(
                    f"SELECT {_COLUMNS} FROM agent_memories "
                    "WHERE user_id = $1 AND COALESCE(repo, '') = $2 "
                    "AND COALESCE(project_id, '') = $3 AND status='active' "
                    "ORDER BY created_at DESC, id",
                    user_id,
                    r_key,
                    p_key,
                )
            else:
                active = await conn.fetch(
                    f"SELECT {_LEGACY_COLUMNS} FROM agent_memories "
                    "WHERE user_id = $1 AND COALESCE(repo, '') = $2 AND status='active' "
                    "ORDER BY created_at DESC, id",
                    user_id,
                    r_key,
                )
            by_proj = bool(p_key)
            archived = await conn.fetch(
                _archive_page_sql(
                    has_cursor=before is not None, by_project=by_proj, has_project_col=has_proj
                ),
                user_id,
                p_key if by_proj else r_key,
                *((before, before_id) if before is not None else ()),
            )
            pending = (
                await _pending(conn, user_id, repo, project_id, has_project_col=has_proj)
                if (repo is not None or project_id is not None)
                else []
            )
            enabled = await _enabled(conn, user_id, repo, project_id, has_project_col=has_proj)
            native_import = await _imports_notes(
                conn, user_id, repo, project_id, has_project_col=has_proj
            )
        page = archived[:50]
        return AgentMemoryScopeView(
            repo=repo,
            project_id=project_id,
            enabled=enabled,
            native_import=native_import,
            memories=[_memory(row) for row in active],
            pending=[_memory(row) for row in pending],
            archived=[_memory(row) for row in page],
            archived_next_cursor=(
                f"{page[-1]['archived_at'].isoformat()}|{page[-1]['id']}"
                if len(archived) > 50
                else None
            ),
        ).model_dump(mode="json")

    async def add_memory(
        self,
        user_id: str,
        repo: str | None,
        content: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Save a memory the owner wrote; it takes effect immediately.

        Raises:
            ProjectNotFound: ``project_id`` names no active project of the owner's. The other
                writes that take one refuse it alike, but an edit may stay in a deleted project.
        """
        _scope_keys(repo, project_id)
        content = normalize_memory(content, by_owner=True)
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await _require_project(conn, user_id, project_id)
            active = await _active(conn, user_id, repo, project_id)
            for row in active:
                if memory_key(row["content"]) == memory_key(content):
                    if row["origin"] != "manual":
                        row = await conn.fetchrow(
                            f"""
                            UPDATE agent_memories
                            SET origin = 'manual', version = version + 1,
                                updated_at = clock_timestamp()
                            WHERE id = $1
                            RETURNING {_COLUMNS}
                            """,
                            row["id"],
                        )
                    return _view(row)
            await _make_room(conn, user_id, repo, active, project_id=project_id)
            row = await _insert(
                conn,
                user_id,
                repo,
                content,
                project_id=project_id,
                origin="manual",
                source_job_ids=[],
            )
        return _view(row)

    async def _owned_memory(
        self,
        conn: Any,
        user_id: str,
        memory_id: str,
        *,
        status: str | None = None,
        version: int | None = None,
    ) -> asyncpg.Record:
        """The owner's memory, locked, in ``status`` and at ``version`` where given."""
        row = await conn.fetchrow(
            f"SELECT {_COLUMNS} FROM agent_memories WHERE id = $1 AND user_id = $2 FOR UPDATE",
            memory_id,
            user_id,
        )
        if row is None or (status is not None and row["status"] != status):
            raise AgentMemoryNotFound
        if version is not None and row["version"] != version:
            raise AgentMemoryConflict
        return row

    async def update_memory(
        self,
        user_id: str,
        memory_id: str,
        *,
        content: str,
        repo: str | None,
        project_id: str | None = None,
        expected_version: int,
    ) -> dict[str, Any]:
        """Rewrite or move an active memory at the version the owner examined; the edit makes it manual."""
        _scope_keys(repo, project_id)
        content = normalize_memory(content, by_owner=True)
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            row = await self._owned_memory(
                conn,
                user_id,
                memory_id,
                status="active",
                version=expected_version,
            )
            moved = (repo, project_id) != (row["repo"], row["project_id"])
            if moved:
                await _require_project(conn, user_id, project_id)
            active = await _active(conn, user_id, repo, project_id)
            _refuse_repeat(active, content, memory_id)
            if moved:
                await _make_room(conn, user_id, repo, active, project_id=project_id)
            row = await conn.fetchrow(
                f"""
                UPDATE agent_memories
                SET content = $2, description = $3, repo = $4, project_id = $5, origin = 'manual',
                    version = version + 1, updated_at = clock_timestamp()
                WHERE id = $1
                RETURNING {_COLUMNS}
                """,
                memory_id,
                content,
                describe(content),
                repo or None,
                project_id or None,
            )
        return _view(row)

    async def delete_memory(self, user_id: str, memory_id: str, *, expected_version: int) -> None:
        """Delete one memory permanently at the version the owner examined."""
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await self._owned_memory(conn, user_id, memory_id, version=expected_version)
            await conn.execute("DELETE FROM agent_memories WHERE id = $1", memory_id)

    async def restore_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        """Make an archived memory active again, within its scope's limit."""
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            row = await self._owned_memory(
                conn,
                user_id,
                memory_id,
                status="archived",
                version=expected_version,
            )
            repo, project_id = row["repo"], row["project_id"]
            active = await _active(conn, user_id, repo, project_id)
            _refuse_repeat(active, row["content"])
            await _make_room(conn, user_id, repo, active, project_id=project_id)
            row = await conn.fetchrow(
                f"""
                UPDATE agent_memories
                SET status = 'active', archived_at = NULL, superseded_by = NULL,
                    version = version + 1, updated_at = clock_timestamp()
                WHERE id = $1
                RETURNING {_COLUMNS}
                """,
                memory_id,
            )
        return _view(row)

    async def approve_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        """Make an imported memory that waits for approval active, within its scope's limit."""
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            row = await self._owned_memory(
                conn,
                user_id,
                memory_id,
                status="pending",
                version=expected_version,
            )
            repo, project_id = row["repo"], row["project_id"]
            earlier = await _approved_earlier_version(conn, user_id, memory_id)
            _refuse_repeat(await _active(conn, user_id, repo, project_id), row["content"], earlier)
            if earlier is not None:
                await _archive(conn, earlier, superseded_by=memory_id)
            await _make_room(
                conn,
                user_id,
                repo,
                await _active(conn, user_id, repo, project_id),
                project_id=project_id,
            )
            row = await conn.fetchrow(
                f"""
                UPDATE agent_memories
                SET status = 'active', version = version + 1, updated_at = clock_timestamp()
                WHERE id = $1
                RETURNING {_COLUMNS}
                """,
                memory_id,
            )
        return _view(row)

    async def set_memory_enabled(
        self,
        user_id: str,
        repo: str | None,
        enabled: bool,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Turn one scope's memory on or off; its memories are kept either way."""
        r_key, p_key = _scope_keys(repo, project_id)
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await _require_project(conn, user_id, project_id)
            await conn.execute(
                """
                INSERT INTO agent_memory_settings (user_id, repo, project_id, enabled)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (user_id, repo, project_id)
                DO UPDATE SET enabled = EXCLUDED.enabled, updated_at = clock_timestamp()
                """,
                user_id,
                r_key,
                p_key,
                enabled,
            )
        return await self.list_memories(user_id, repo, project_id=project_id)

    async def set_native_import(
        self,
        user_id: str,
        repo: str | None,
        enabled: bool,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Turn importing the repository's or project's sandbox notes on or off."""
        r_key, p_key = _scope_keys(repo, project_id)
        if not r_key and not p_key:
            raise ValueError("native_import requires a repository or project scope")
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await _require_project(conn, user_id, project_id)
            if await _has_project_column(conn):
                await conn.execute(
                    """
                    INSERT INTO agent_memory_settings (user_id, repo, project_id, enabled, native_import)
                    VALUES ($1, $2, $3, TRUE, $4)
                    ON CONFLICT (user_id, repo, project_id) DO UPDATE
                    SET native_import = EXCLUDED.native_import, updated_at = clock_timestamp()
                    """,
                    user_id,
                    r_key,
                    p_key,
                    enabled,
                )
            else:
                await conn.execute(
                    """
                    INSERT INTO agent_memory_settings (user_id, repo, enabled, native_import)
                    VALUES ($1, $2, TRUE, $3)
                    ON CONFLICT (user_id, repo) DO UPDATE
                    SET native_import = EXCLUDED.native_import, updated_at = clock_timestamp()
                    """,
                    user_id,
                    r_key,
                    enabled,
                )
        return await self.list_memories(user_id, repo, project_id=project_id)

    async def native_import_enabled(
        self,
        user_id: str,
        repo: str | None,
        *,
        project_id: str | None = None,
    ) -> bool:
        """Whether a turn gives its sandbox notes: its memory and importing are on."""
        r_key, p_key = _scope_keys(repo, project_id)
        if not r_key and not p_key:
            return False
        async with self._pool.acquire() as conn:
            if await _has_project_column(conn):
                row = await conn.fetchrow(
                    "SELECT enabled, native_import FROM agent_memory_settings "
                    "WHERE user_id = $1 AND repo = $2 AND project_id = $3",
                    user_id,
                    r_key,
                    p_key,
                )
            else:
                row = await conn.fetchrow(
                    "SELECT enabled, native_import FROM agent_memory_settings "
                    "WHERE user_id = $1 AND repo = $2",
                    user_id,
                    r_key,
                )
        return row is None or (row["enabled"] is not False and row["native_import"] is not False)

    async def memory_projects(self, user_id: str) -> list[str]:
        """Repositories the owner worked in or keeps memories or a switch for."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT repo FROM agent_threads
                WHERE user_id = $1 AND repo IS NOT NULL AND repo <> '' AND deleted_at IS NULL
                UNION
                SELECT repo FROM agent_memories WHERE user_id = $1 AND repo IS NOT NULL
                UNION
                SELECT repo FROM agent_memory_settings WHERE user_id = $1 AND repo <> ''
                ORDER BY repo
                """,
                user_id,
            )
        return [str(row["repo"]) for row in rows]

    async def memory_named_projects(self, user_id: str) -> list[dict[str, str]]:
        """Active Named Projects the owner created or keeps memories/switches for."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT p.id, p.name
                FROM agent_projects p
                WHERE p.user_id = $1 AND p.deleted_at IS NULL
                ORDER BY p.normalized_name, p.id
                """,
                user_id,
            )
        return [{"id": str(row["id"]), "name": str(row["name"])} for row in rows]

    async def clear_memories(
        self, user_id: str, repo: str | None, *, project_id: str | None = None
    ) -> None:
        """Delete every memory in one scope, archived ones included."""
        r_key, p_key = _scope_keys(repo, project_id)
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await conn.execute(
                "DELETE FROM agent_memories "
                "WHERE user_id = $1 AND COALESCE(repo, '') = $2 AND COALESCE(project_id, '') = $3",
                user_id,
                r_key,
                p_key,
            )

    async def task_memories(
        self, user_id: str, repo: str | None, *, project_id: str | None = None
    ) -> dict[str, Any]:
        """Return the active memories a task follows, newest first per scope."""
        _scope_keys(repo, project_id)
        scopes: dict[str, list[dict[str, Any]]] = {"project": [], "user": []}
        async with self._pool.acquire() as conn:
            targets: tuple[tuple[str, str | None, str | None], ...] = (
                ("project", repo, project_id),
                ("user", None, None),
            )
            for scope, s_repo, s_project in targets:
                if scope == "project" and s_repo is None and s_project is None:
                    continue
                if not await _enabled(conn, user_id, s_repo, s_project):
                    continue
                r_key, p_key = _scope_keys(s_repo, s_project)
                rows = await conn.fetch(
                    f"SELECT {_COLUMNS} FROM agent_memories "
                    "WHERE user_id = $1 AND COALESCE(repo, '') = $2 "
                    "AND COALESCE(project_id, '') = $3 AND status = 'active' "
                    "ORDER BY updated_at DESC, created_at DESC, id",
                    user_id,
                    r_key,
                    p_key,
                )
                scopes[scope] = [_view(row) for row in rows]
        extra = {"project_id": project_id} if project_id is not None else {}
        return {"repo": repo, **extra, **scopes}

    async def mark_memories_used(self, user_id: str, memory_ids: list[str]) -> None:
        """Record that these memories were given to a task."""
        if not memory_ids:
            return
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_memories SET last_used_at = clock_timestamp() "
                "WHERE user_id = $1 AND id = ANY($2::text[])",
                user_id,
                memory_ids,
            )

    async def save_agent_memory(
        self, task: MemoryTask, content: str, *, all_projects: bool
    ) -> dict[str, Any]:
        """Save a memory an agent wrote during ``task``, while its attempt runs.

        It belongs to the task's repository unless ``all_projects`` is set or
        the task has none. An identical active memory gains this task as a
        source instead of a copy.
        """
        content = normalize_memory(content)
        async with self._pool.acquire() as conn, conn.transaction():
            user_id, job_id = task.user_id, task.job_id
            await _lock(conn, user_id)
            task_repo, task_project_id = await _live_task_scope(conn, task)
            repo = None if all_projects else task_repo
            project_id = None if all_projects else task_project_id
            if not await _enabled(conn, user_id, repo, project_id):
                raise AgentMemoryDisabled("Memory is turned off for this scope.")
            active = await _active(conn, user_id, repo, project_id)
            match = next(
                (row for row in active if memory_key(row["content"]) == memory_key(content)), None
            )
            if match is not None:
                row = await _add_source(conn, match["id"], job_id)
            else:
                await _make_room(conn, user_id, repo, active, project_id=project_id)
                row = await _insert(
                    conn,
                    user_id,
                    repo,
                    content,
                    project_id=project_id,
                    origin="agent",
                    source_job_ids=[job_id],
                )
        return _view(row)

    async def replace_agent_memory(
        self, task: MemoryTask, memory_id: str, content: str
    ) -> dict[str, Any]:
        """Replace a memory the task can see with new text, archiving the old one.

        The replacement keeps the old memory's scope, and the archived memory
        names it in ``superseded_by`` so the owner can undo the change.
        """
        content = normalize_memory(content)
        async with self._pool.acquire() as conn, conn.transaction():
            user_id, job_id = task.user_id, task.job_id
            await _lock(conn, user_id)
            old = await self._visible_memory(conn, task, memory_id)
            if memory_key(old["content"]) == memory_key(content):
                return _view(old)
            active = await _active(conn, user_id, old["repo"], old["project_id"])
            match = next(
                (
                    row
                    for row in active
                    if row["id"] != memory_id and memory_key(row["content"]) == memory_key(content)
                ),
                None,
            )
            if match is not None:
                new = await _add_source(conn, match["id"], job_id)
            else:
                new = await _insert(
                    conn,
                    user_id,
                    old["repo"],
                    content,
                    project_id=old["project_id"],
                    origin="agent",
                    source_job_ids=[job_id],
                )
            await _archive(conn, memory_id, superseded_by=new["id"])
        return _view(new)

    async def archive_agent_memory(self, task: MemoryTask, memory_id: str) -> dict[str, Any]:
        """Archive a memory the task can see; the owner can restore it."""
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, task.user_id)
            await self._visible_memory(conn, task, memory_id)
            row = await _archive(conn, memory_id, superseded_by=None)
        return _view(row)

    async def _visible_memory(self, conn: Any, task: MemoryTask, memory_id: str) -> asyncpg.Record:
        """An active memory of the task's repository/project or the user, in a scope that is on."""
        user_id = task.user_id
        task_repo, task_project_id = await _live_task_scope(conn, task)
        row = await self._owned_memory(conn, user_id, memory_id, status="active")
        in_global = row["repo"] is None and row["project_id"] is None
        in_repo = task_repo is not None and row["repo"] == task_repo and row["project_id"] is None
        in_project = (
            task_project_id is not None
            and row["project_id"] == task_project_id
            and row["repo"] is None
        )
        if not (in_global or in_repo or in_project):
            raise AgentMemoryNotFound
        if not await _enabled(conn, user_id, row["repo"], row["project_id"]):
            raise AgentMemoryDisabled("Memory is turned off for this scope.")
        return row

    async def import_native_memories(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str,
        memories: list[NativeMemory],
    ) -> dict[str, Any] | None:
        """Import the memories a turn's sandbox notes make into the job's repository.

        Unless its owner turned importing off for that repository (a turn's
        claim says whether to send notes, and the owner may switch it since).
        ``None`` when the attempt no longer holds the job's live lease, and the
        state ``wrong_runtime`` when the notes are not those of the job's own
        agent, ``runtime``: a chat imports only notes its own agent keeps.
        Otherwise what happened, by ``state`` and counts. Each text imported
        into the repository once, under any name, is recorded and never
        imported again, so what the owner does with it sticks.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            user_id = await conn.fetchval("SELECT user_id FROM agent_jobs WHERE id = $1", job_id)
            if user_id is None:
                return None
            await _lock(conn, user_id)
            job = await _leased_job(conn, user_id, job_id, attempt_id, lease_generation)
            if job is None:
                return None
            if job["runtime"] != runtime or any(m.runtime != runtime for m in memories):
                return {"state": "wrong_runtime"}
            repo, project_id = job["repo"], job["project_id"]
            if job["stopped"]:
                return {"state": "stopped"}
            if repo is None and project_id is None:
                return {"state": "no_repository"}
            if not await _enabled(conn, user_id, repo, project_id):
                return {"state": "memory_off"}
            if not await _imports_notes(conn, user_id, repo, project_id):
                return {"state": "import_off"}
            counts = await _import_native(
                conn, user_id, repo, job_id, memories, project_id=project_id
            )
        return {"state": "imported", **counts}

    async def purge_memories(self) -> None:
        """Forget archives older than the retention period, in bounded transactions and a bounded pass."""
        started = monotonic()
        deleted = 0
        for _ in range(_PURGE_MAX_BATCHES):
            async with self._pool.acquire() as conn, conn.transaction():
                await conn.execute("SET LOCAL statement_timeout = '5s'")
                result = await conn.execute(
                    """
                    WITH expired AS MATERIALIZED (
                        SELECT id FROM agent_memories
                        WHERE status = 'archived'
                          AND archived_at < statement_timestamp() - make_interval(days => $1)
                        ORDER BY archived_at, id
                        LIMIT $2 FOR UPDATE SKIP LOCKED
                    )
                    DELETE FROM agent_memories m USING expired e WHERE m.id = e.id
                    """,
                    ARCHIVE_RETENTION_DAYS,
                    _PURGE_BATCH_SIZE,
                )
            batch = int(result.split()[-1])
            deleted += batch
            if batch < _PURGE_BATCH_SIZE:
                break
        logger.info(
            "agent_memory_retention_pass",
            extra={
                "deleted": deleted,
                "batch_limit_reached": batch == _PURGE_BATCH_SIZE,
                "duration_seconds": monotonic() - started,
            },
        )

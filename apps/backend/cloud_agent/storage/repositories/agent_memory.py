"""Postgres storage for durable memories."""

from __future__ import annotations

from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Any, override
from uuid import uuid4

from cloud_agent.logging_utils import get_logger
from cloud_agent.memory.agent_memory import (
    ACTIVE_LIMIT,
    ARCHIVE_RETENTION_DAYS,
    PENDING_LIMIT,
    AgentMemoryConflict,
    AgentMemoryDisabled,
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
from cloud_agent.ports.agent_memory import AgentMemoryRepository
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.mcp_residency import lock_mcp_residency

if TYPE_CHECKING:
    from collections.abc import Mapping

    import asyncpg

    from cloud_agent.domain.agent_memory import MemoryTask, NativeMemory

_COLUMNS = (
    "id, repo, content, description, status, origin, source_job_ids, version, "
    "created_at, updated_at, last_used_at, archived_at"
)
_PURGE_BATCH_SIZE = 500
_PURGE_MAX_BATCHES = 10
logger = get_logger(__name__)


def _archive_page_sql(*, has_cursor: bool) -> str:
    """Keep the cursor as an index bound even for generic prepared plans."""
    cursor = "AND (archived_at,id) < ($3,$4) " if has_cursor else ""
    return (
        f"SELECT {_COLUMNS} FROM agent_memories "
        "WHERE user_id=$1 AND COALESCE(repo, '')=$2 AND status='archived' "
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


async def _enabled(conn: Any, user_id: str, repo: str | None) -> bool:
    """Read the scope's switch; memory is on until its owner turns it off."""
    enabled = await conn.fetchval(
        "SELECT enabled FROM agent_memory_settings WHERE user_id = $1 AND repo = $2",
        user_id,
        repo or "",
    )
    return enabled is not False


async def _imports_notes(conn: Any, user_id: str, repo: str | None) -> bool:
    """Whether the repository takes its sandboxes' notes: on until its owner turns it off."""
    if repo is None:
        return False
    native_import = await conn.fetchval(
        "SELECT native_import FROM agent_memory_settings WHERE user_id = $1 AND repo = $2",
        user_id,
        repo,
    )
    return native_import is not False


async def _active(conn: Any, user_id: str, repo: str | None) -> list[asyncpg.Record]:
    return await conn.fetch(
        f"SELECT {_COLUMNS} FROM agent_memories "
        "WHERE user_id = $1 AND repo IS NOT DISTINCT FROM $2 AND status = 'active' "
        "ORDER BY created_at DESC, id",
        user_id,
        repo,
    )


def _same_text(memories: list[asyncpg.Record], content: str) -> asyncpg.Record | None:
    """The one of these memories that already says ``content``, if any."""
    key = memory_key(content)
    return next((row for row in memories if memory_key(row["content"]) == key), None)


async def _pending(conn: Any, user_id: str, repo: str) -> list[asyncpg.Record]:
    """The repository's imported memories that wait for their owner's approval."""
    return await conn.fetch(
        f"SELECT {_COLUMNS} FROM agent_memories "
        "WHERE user_id = $1 AND repo = $2 AND status = 'pending' "
        "ORDER BY created_at DESC, id",
        user_id,
        repo,
    )


async def _make_room(conn: Any, user_id: str, repo: str | None, active: list[Any]) -> None:
    """Archive one automatic memory when the scope is full, or refuse with ``AgentMemoryFull``.

    An imported one goes before any an agent saved, the least recently used first; one the
    owner wrote or edited never does.
    """
    if len(active) < ACTIVE_LIMIT:
        return
    archived = await conn.fetchval(
        """
        UPDATE agent_memories
        SET status = 'archived', archived_at = clock_timestamp(),
            updated_at = clock_timestamp(), version = version + 1
        WHERE id = (
            SELECT id FROM agent_memories
            WHERE user_id = $1 AND repo IS NOT DISTINCT FROM $2
              AND status = 'active' AND origin IN ('agent', 'native')
            ORDER BY origin = 'native' DESC, COALESCE(last_used_at, updated_at), created_at, id
            LIMIT 1
        )
        RETURNING id
        """,
        user_id,
        repo,
    )
    if archived is None:
        raise AgentMemoryFull("This scope already holds its limit of saved memories.")


async def _insert(
    conn: Any,
    user_id: str,
    repo: str | None,
    content: str,
    *,
    origin: str,
    source_job_ids: list[str],
    status: str = "active",
) -> asyncpg.Record:
    return await conn.fetchrow(
        f"""
        INSERT INTO agent_memories
            (id, user_id, repo, content, description, origin, source_job_ids, status)
        VALUES ($1, $2, $3, $4, $5, $6, $7::text[], $8)
        RETURNING {_COLUMNS}
        """,
        uuid4().hex,
        user_id,
        repo,
        content,
        describe(content),
        origin,
        source_job_ids,
        status,
    )


async def _live_task_repo(conn: Any, task: MemoryTask) -> str | None:
    """The repository, or ``None``, of a task whose attempt is still the running one.

    The job and attempt rows are share-locked in the write's own transaction, so a task
    stopped or superseded after its token was accepted cannot write.
    """
    row = await conn.fetchrow(
        f"""
        SELECT NULLIF(t.repo, '') AS repo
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
    return row["repo"]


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
    """The job's repository, agent and whether it was stopped, while its attempt's lease lives.

    Share-locked, as :func:`_live_task_repo` does.
    """
    return await conn.fetchrow(
        f"""
        SELECT NULLIF(t.repo, '') AS repo, j.runtime,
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
    conn: Any, user_id: str, repo: str, digests: list[str]
) -> dict[str, str | None]:
    """Which of these texts the repository imported before, each with the memory it became.

    Marks each as sent now, so trimming keeps what the owner decided about a note a chat
    still sends.
    """
    rows = await conn.fetch(
        """
        UPDATE agent_native_memory_imports SET seen_at = clock_timestamp()
        WHERE user_id = $1 AND repo = $2 AND content_digest = ANY($3::text[])
        RETURNING content_digest, memory_id
        """,
        user_id,
        repo,
        digests,
    )
    return {row["content_digest"]: row["memory_id"] for row in rows}


async def _previous_native(
    conn: Any, user_id: str, repo: str, memory: NativeMemory
) -> asyncpg.Record | None:
    """The active or pending imported memory the note's last import under its name became."""
    return await conn.fetchrow(
        """
        SELECT m.id, m.status
        FROM agent_native_memory_imports i
        JOIN agent_memories m ON m.id = i.memory_id
        WHERE i.user_id = $1 AND i.repo = $2 AND i.runtime = $3 AND i.name = $4
          AND m.user_id = $1 AND m.repo = $2
          AND m.status IN ('active', 'pending') AND m.origin = 'native'
        ORDER BY i.imported_at DESC, i.content_digest
        LIMIT 1
        """,
        user_id,
        repo,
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
          ON i.user_id = mine.user_id AND i.repo = mine.repo
         AND i.runtime = mine.runtime AND i.name = mine.name
        JOIN agent_memories m ON m.id = i.memory_id
        WHERE mine.user_id = $1 AND mine.memory_id = $2
          AND m.id <> $2 AND m.user_id = $1 AND m.repo = mine.repo
          AND m.status = 'active' AND m.origin = 'native'
        ORDER BY i.imported_at DESC, i.content_digest
        LIMIT 1
        """,
        user_id,
        memory_id,
    )


async def _record_import(
    conn: Any, user_id: str, repo: str, digest: str, memory: NativeMemory, memory_id: str
) -> None:
    await conn.execute(
        """
        INSERT INTO agent_native_memory_imports
            (user_id, repo, content_digest, runtime, name, memory_id, imported_at, seen_at)
        VALUES ($1, $2, $3, $4, $5, $6, clock_timestamp(), clock_timestamp())
        ON CONFLICT (user_id, repo, content_digest) DO NOTHING
        """,
        user_id,
        repo,
        digest,
        memory.runtime,
        memory.name,
        memory_id,
    )


async def _trim_imports(conn: Any, user_id: str, repo: str) -> None:
    """Keep the import records the repository's sandboxes sent most recently."""
    await conn.execute(
        """
        DELETE FROM agent_native_memory_imports
        WHERE user_id = $1 AND repo = $2 AND content_digest IN (
            SELECT content_digest FROM agent_native_memory_imports
            WHERE user_id = $1 AND repo = $2
            ORDER BY seen_at DESC, content_digest DESC
            OFFSET $3
        )
        """,
        user_id,
        repo,
        IMPORT_RECORD_LIMIT,
    )


async def _import_native(
    conn: Any, user_id: str, repo: str, job_id: str, memories: list[NativeMemory]
) -> dict[str, int]:
    """Hold each memory not imported before for its owner's approval; the counts by outcome.

    No task sees an imported memory before then: anything that runs as the member can write
    a note. A text that is already a memory gains this turn as a source. A note's new version
    replaces its earlier import while that still waits. Past ``PENDING_LIMIT`` waiting
    memories, a note waits, unrecorded, for a later turn.
    """
    counts = dict.fromkeys(("imported", "replaced", "linked", "known", "full"), 0)
    digests = [native_memory_digest(memory.content) for memory in memories]
    known = await _import_records(conn, user_id, repo, digests)
    # The memories this turn's notes stand for: none gives way to another.
    keep = {memory_id for memory_id in known.values() if memory_id is not None}
    for memory, digest in zip(memories, digests, strict=True):
        if digest in known:
            counts["known"] += 1
            continue
        pending = await _pending(conn, user_id, repo)
        scope = [*await _active(conn, user_id, repo), *pending]
        previous = await _previous_native(conn, user_id, repo, memory)
        # Only a waiting import gives way, and only when no other note still has its text.
        replaced = (
            previous["id"]
            if previous is not None
            and previous["status"] == "pending"
            and previous["id"] not in keep
            else None
        )
        match = _same_text(scope, memory.content)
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
                origin="native",
                source_job_ids=[job_id],
                status="pending",
            )
            memory_id, outcome = row["id"], "imported" if replaced is None else "replaced"
        if replaced is not None and replaced != memory_id:
            # Its import record keeps its text from being proposed again.
            await conn.execute("DELETE FROM agent_memories WHERE id = $1", replaced)
        await _record_import(conn, user_id, repo, digest, memory, memory_id)
        known[digest] = memory_id
        keep.add(memory_id)
        counts[outcome] += 1
    if counts["imported"] + counts["replaced"] + counts["linked"]:
        await _trim_imports(conn, user_id, repo)
    return counts


class PostgresAgentMemoryRepository(AgentMemoryRepository):
    """One row per memory; every write holds its owner's lock."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._pool = pool

    @override
    async def list_memories(
        self, user_id: str, repo: str | None, *, archive_cursor: str | None = None
    ) -> dict[str, Any]:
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
            active = await conn.fetch(
                f"SELECT {_COLUMNS} FROM agent_memories "
                "WHERE user_id = $1 AND COALESCE(repo, '') = $2 AND status='active' "
                "ORDER BY created_at DESC, id",
                user_id,
                repo or "",
            )
            archived = await conn.fetch(
                _archive_page_sql(has_cursor=before is not None),
                user_id,
                repo or "",
                *((before, before_id) if before is not None else ()),
            )
            pending = await _pending(conn, user_id, repo) if repo is not None else []
            enabled = await _enabled(conn, user_id, repo)
            native_import = await _imports_notes(conn, user_id, repo)
        page = archived[:50]
        return AgentMemoryScopeView(
            repo=repo,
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

    @override
    async def add_memory(self, user_id: str, repo: str | None, content: str) -> dict[str, Any]:
        content = normalize_memory(content)
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            active = await _active(conn, user_id, repo)
            row = _same_text(active, content)
            if row is not None:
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
            await _make_room(conn, user_id, repo, active)
            row = await _insert(conn, user_id, repo, content, origin="manual", source_job_ids=[])
        return _view(row)

    async def _owned_memory(
        self,
        conn: Any,
        user_id: str,
        memory_id: str,
        *,
        status: str | None = None,
        version: int | None = None,
        action: str = "",
    ) -> asyncpg.Record:
        """The owner's memory, locked, in ``status`` and at ``version`` where given."""
        row = await conn.fetchrow(
            f"SELECT {_COLUMNS} FROM agent_memories WHERE id = $1 AND user_id = $2 FOR UPDATE",
            memory_id,
            user_id,
        )
        if row is None or (status is not None and row["status"] != status):
            raise AgentMemoryNotFound("Memory not found.")
        if version is not None and row["version"] != version:
            raise AgentMemoryConflict(f"Memory changed. Refresh before {action}.")
        return row

    @override
    async def update_memory(
        self,
        user_id: str,
        memory_id: str,
        *,
        content: str,
        repo: str | None,
        expected_version: int,
    ) -> dict[str, Any]:
        content = normalize_memory(content)
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            row = await self._owned_memory(
                conn,
                user_id,
                memory_id,
                status="active",
                version=expected_version,
                action="saving",
            )
            active = [m for m in await _active(conn, user_id, repo) if m["id"] != memory_id]
            twin = _same_text(active, content)
            if twin is not None:
                await _archive(conn, twin["id"], superseded_by=memory_id)
                active.remove(twin)
            if repo != row["repo"]:
                await _make_room(conn, user_id, repo, active)
            row = await conn.fetchrow(
                f"""
                UPDATE agent_memories
                SET content = $2, description = $3, repo = $4, origin = 'manual',
                    version = version + 1, updated_at = clock_timestamp()
                WHERE id = $1
                RETURNING {_COLUMNS}
                """,
                memory_id,
                content,
                describe(content),
                repo,
            )
        return _view(row)

    @override
    async def delete_memory(self, user_id: str, memory_id: str, *, expected_version: int) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await self._owned_memory(
                conn, user_id, memory_id, version=expected_version, action="removing it"
            )
            await conn.execute("DELETE FROM agent_memories WHERE id = $1", memory_id)

    @override
    async def restore_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            row = await self._owned_memory(
                conn,
                user_id,
                memory_id,
                status="archived",
                version=expected_version,
                action="restoring it",
            )
            repo = row["repo"]
            active = await _active(conn, user_id, repo)
            twin = _same_text(active, row["content"])
            if twin is not None:
                await conn.execute("DELETE FROM agent_memories WHERE id = $1", memory_id)
                return _view(twin)
            await _make_room(conn, user_id, repo, active)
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

    @override
    async def approve_memory(
        self, user_id: str, memory_id: str, *, expected_version: int
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            row = await self._owned_memory(
                conn,
                user_id,
                memory_id,
                status="pending",
                version=expected_version,
                action="approving it",
            )
            repo = row["repo"]
            earlier = await _approved_earlier_version(conn, user_id, memory_id)
            active = [m for m in await _active(conn, user_id, repo) if m["id"] != earlier]
            twin = _same_text(active, row["content"])
            if earlier is not None:
                await _archive(
                    conn, earlier, superseded_by=memory_id if twin is None else twin["id"]
                )
            if twin is not None:
                for job_id in row["source_job_ids"]:
                    twin = await _add_source(conn, twin["id"], job_id)
                # Its import record stays, which keeps the note from being proposed again.
                await conn.execute("DELETE FROM agent_memories WHERE id = $1", memory_id)
                return _view(twin)
            await _make_room(conn, user_id, repo, active)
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

    @override
    async def set_memory_enabled(
        self, user_id: str, repo: str | None, enabled: bool
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await conn.execute(
                """
                INSERT INTO agent_memory_settings (user_id, repo, enabled)
                VALUES ($1, $2, $3)
                ON CONFLICT (user_id, repo)
                DO UPDATE SET enabled = EXCLUDED.enabled, updated_at = clock_timestamp()
                """,
                user_id,
                repo or "",
                enabled,
            )
        return await self.list_memories(user_id, repo)

    @override
    async def set_native_import(self, user_id: str, repo: str, enabled: bool) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await conn.execute(
                """
                INSERT INTO agent_memory_settings (user_id, repo, enabled, native_import)
                VALUES ($1, $2, TRUE, $3)
                ON CONFLICT (user_id, repo) DO UPDATE
                SET native_import = EXCLUDED.native_import, updated_at = clock_timestamp()
                """,
                user_id,
                repo,
                enabled,
            )
        return await self.list_memories(user_id, repo)

    @override
    async def native_import_enabled(self, user_id: str, repo: str | None) -> bool:
        if repo is None:
            return False
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT enabled, native_import FROM agent_memory_settings "
                "WHERE user_id = $1 AND repo = $2",
                user_id,
                repo,
            )
        # As `_enabled` and `_imports_notes` read it.
        return row is None or (row["enabled"] is not False and row["native_import"] is not False)

    @override
    async def memory_projects(self, user_id: str) -> list[str]:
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

    @override
    async def clear_memories(self, user_id: str, repo: str | None) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, user_id)
            await conn.execute(
                "DELETE FROM agent_memories WHERE user_id = $1 AND repo IS NOT DISTINCT FROM $2",
                user_id,
                repo,
            )

    @override
    async def task_memories(self, user_id: str, repo: str | None) -> dict[str, Any]:
        scopes: dict[str, list[dict[str, Any]]] = {"project": [], "user": []}
        async with self._pool.acquire() as conn:
            for scope, scope_repo in (("project", repo), ("user", None)):
                if scope == "project" and repo is None:
                    continue
                if not await _enabled(conn, user_id, scope_repo):
                    continue
                rows = await conn.fetch(
                    f"SELECT {_COLUMNS} FROM agent_memories "
                    "WHERE user_id = $1 AND repo IS NOT DISTINCT FROM $2 AND status = 'active' "
                    "ORDER BY updated_at DESC, created_at DESC, id",
                    user_id,
                    scope_repo,
                )
                scopes[scope] = [_view(row) for row in rows]
        return {"repo": repo, **scopes}

    @override
    async def mark_memories_used(self, user_id: str, memory_ids: list[str]) -> None:
        if not memory_ids:
            return
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_memories SET last_used_at = clock_timestamp() "
                "WHERE user_id = $1 AND id = ANY($2::text[])",
                user_id,
                memory_ids,
            )

    @override
    async def save_agent_memory(
        self, task: MemoryTask, content: str, *, all_projects: bool
    ) -> dict[str, Any]:
        content = normalize_memory(content)
        async with self._pool.acquire() as conn, conn.transaction():
            user_id, job_id = task.user_id, task.job_id
            await _lock(conn, user_id)
            task_repo = await _live_task_repo(conn, task)
            repo = None if all_projects else task_repo
            if not await _enabled(conn, user_id, repo):
                raise AgentMemoryDisabled("Memory is turned off for this scope.")
            active = await _active(conn, user_id, repo)
            match = _same_text(active, content)
            if match is not None:
                row = await _add_source(conn, match["id"], job_id)
            else:
                await _make_room(conn, user_id, repo, active)
                row = await _insert(
                    conn, user_id, repo, content, origin="agent", source_job_ids=[job_id]
                )
        return _view(row)

    @override
    async def replace_agent_memory(
        self, task: MemoryTask, memory_id: str, content: str
    ) -> dict[str, Any]:
        content = normalize_memory(content)
        async with self._pool.acquire() as conn, conn.transaction():
            user_id, job_id = task.user_id, task.job_id
            await _lock(conn, user_id)
            old = await self._visible_memory(conn, task, memory_id)
            if memory_key(old["content"]) == memory_key(content):
                return _view(old)
            # Never the old one itself: its text differs.
            match = _same_text(await _active(conn, user_id, old["repo"]), content)
            if match is not None:
                new = await _add_source(conn, match["id"], job_id)
            else:
                new = await _insert(
                    conn, user_id, old["repo"], content, origin="agent", source_job_ids=[job_id]
                )
            await _archive(conn, memory_id, superseded_by=new["id"])
        return _view(new)

    @override
    async def archive_agent_memory(self, task: MemoryTask, memory_id: str) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock(conn, task.user_id)
            await self._visible_memory(conn, task, memory_id)
            row = await _archive(conn, memory_id, superseded_by=None)
        return _view(row)

    async def _visible_memory(self, conn: Any, task: MemoryTask, memory_id: str) -> asyncpg.Record:
        """An active memory of the task's repository or the user, in a scope that is on."""
        user_id = task.user_id
        task_repo = await _live_task_repo(conn, task)
        row = await self._owned_memory(conn, user_id, memory_id, status="active")
        if row["repo"] not in (None, task_repo):
            raise AgentMemoryNotFound("Memory not found.")
        if not await _enabled(conn, user_id, row["repo"]):
            raise AgentMemoryDisabled("Memory is turned off for this scope.")
        return row

    @override
    async def import_native_memories(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str,
        memories: list[NativeMemory],
    ) -> dict[str, Any] | None:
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
            repo = job["repo"]
            if job["stopped"]:
                return {"state": "stopped"}
            if repo is None:
                return {"state": "no_repository"}
            if not await _enabled(conn, user_id, repo):
                return {"state": "memory_off"}
            if not await _imports_notes(conn, user_id, repo):
                return {"state": "import_off"}
            counts = await _import_native(conn, user_id, repo, job_id, memories)
        return {"state": "imported", **counts}

    @override
    async def purge_memories(self) -> None:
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

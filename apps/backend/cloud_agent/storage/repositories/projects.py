"""Named multi-repository projects and frozen thread repository snapshots."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.ids import new_project_id
from cloud_agent.domain.projects import (
    ProjectConflict,
    ProjectNameTaken,
    ProjectNotFound,
    ResolvedProjectRepository,
    trimmed_project_name,
)
from cloud_agent.domain.residency import EndedResidencies
from cloud_agent.storage._sql.conversation_ends import (
    delete_conversations,
    lock_with_side_chats,
    set_archived,
)
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.projects import ProjectConversationsAction

_PROJECT_SELECT = """
SELECT p.id, p.user_id, p.name, p.revision, p.created_at, p.updated_at, p.deleted_at,
       COALESCE((
           SELECT jsonb_agg(
               jsonb_build_object(
                   'repo', pr.repo,
                   'mount_path', pr.mount_path,
                   'ordinal', pr.ordinal
               ) ORDER BY pr.ordinal
           )
           FROM agent_project_repositories pr
           WHERE pr.project_id = p.id
       ), '[]'::jsonb) AS repositories,
       COALESCE(stats.task_count, 0) AS task_count,
       COALESCE(stats.active_count, 0) AS active_count,
       stats.last_activity_at
FROM agent_projects p
LEFT JOIN LATERAL (
    SELECT COUNT(DISTINCT t.id) FILTER (WHERE t.archived_at IS NULL) AS task_count,
           COUNT(j.id) FILTER (
               WHERE t.archived_at IS NULL AND j.state IN ('queued', 'running')
           ) AS active_count,
           MAX(t.last_activity_at) FILTER (WHERE t.archived_at IS NULL) AS last_activity_at
    FROM agent_threads t
    LEFT JOIN agent_jobs j ON j.thread_id = t.id AND j.user_id = p.user_id
    WHERE t.user_id = p.user_id
      AND t.project_id = p.id
      AND t.deleted_at IS NULL
      AND t.side_chat_of IS NULL
      AND t.last_activity_at IS NOT NULL
) stats ON TRUE
"""


def _decode_project(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "name": str(row["name"]),
        "revision": int(row["revision"]),
        "repositories": load_json(row["repositories"]) or [],
        "task_count": int(row["task_count"] or 0),
        "active_count": int(row["active_count"] or 0),
        "last_activity_at": row["last_activity_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "deleted_at": row["deleted_at"],
    }


async def _write_project_repos(
    conn: asyncpg.Connection,
    *,
    project_id: str,
    user_id: str,
    repositories: Sequence[ResolvedProjectRepository],
) -> None:
    await conn.execute("DELETE FROM agent_project_repositories WHERE project_id = $1", project_id)
    if not repositories:
        return
    await conn.executemany(
        """
        INSERT INTO agent_project_repositories (project_id, user_id, repo, mount_path, ordinal)
        VALUES ($1, $2, $3, $4, $5)
        """,
        [(project_id, user_id, item.repo, item.mount_path, item.ordinal) for item in repositories],
    )


async def _project_conversations(
    conn: asyncpg.Connection, *, user_id: str, project_id: str, archived_too: bool
) -> list[str]:
    """The project's main conversations, the unfinished target of a Fork among them."""
    rows = await conn.fetch(
        """
        SELECT id FROM agent_threads
        WHERE user_id = $1 AND project_id = $2
          AND deleted_at IS NULL AND side_chat_of IS NULL
          AND ($3 OR archived_at IS NULL)
        ORDER BY id
        """,
        user_id,
        project_id,
        archived_too,
    )
    return [str(row["id"]) for row in rows]


async def _lock_project_conversations(
    conn: asyncpg.Connection, *, user_id: str, project_id: str, archived_too: bool
) -> tuple[list[str], list[str]]:
    """Lock the project's conversations; their ids, and those with their side chats after them.

    Another request may delete one meanwhile, or a Fork that held its source add its target. So
    they are read again under the locks, and on either everything is given back to a savepoint
    and locked again in one statement, which keeps id order. With every source held, no Fork can
    add another.
    """
    selection: dict[str, Any] = {
        "user_id": user_id,
        "project_id": project_id,
        "archived_too": archived_too,
    }
    while True:
        savepoint = conn.transaction()
        await savepoint.start()
        selected = await _project_conversations(conn, **selection)
        locked = await lock_with_side_chats(conn, selected, user_id)
        if locked is not None:
            current = await _project_conversations(conn, **selection)
            if set(current).issubset(selected):
                await savepoint.commit()
                return selected, locked
        await savepoint.rollback()


async def _mark_admin_sandboxes(conn: asyncpg.Connection, project_id: str) -> None:
    """Have an open admin list read the project's sandboxes again, which show its name.

    The last thing a rename does. It locks each sandbox before its marker, in id order: a write of
    several sandboxes holds them all, but writes their markers in the order of its plan.
    """
    await conn.execute(
        """
        SELECT agent_mark_admin_sandbox_change('sandbox', shown.id)
        FROM (
            SELECT g.id FROM agent_threads t JOIN agent_sandboxes g ON g.origin_thread_id = t.id
            WHERE t.project_id = $1
            ORDER BY g.id FOR NO KEY UPDATE OF g
        ) shown
        """,
        project_id,
    )


class PostgresProjectRepository:
    """Named project CRUD and frozen per-thread repository snapshots."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def list_named_projects(self, *, user_id: str) -> list[dict[str, Any]]:
        """List the owner's active named projects with their repositories and conversation counts."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_PROJECT_SELECT} WHERE p.user_id = $1 AND p.deleted_at IS NULL "
                "ORDER BY COALESCE(stats.last_activity_at, p.updated_at) DESC, p.id DESC",
                user_id,
            )
        return [_decode_project(row) for row in rows]

    async def get_named_project(self, *, user_id: str, project_id: str) -> dict[str, Any] | None:
        """Read one named project owned by ``user_id``, or ``None`` if absent or deleted."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"{_PROJECT_SELECT} WHERE p.user_id = $1 AND p.id = $2 AND p.deleted_at IS NULL",
                user_id,
                project_id,
            )
        return _decode_project(row) if row is not None else None

    async def create_named_project(
        self,
        *,
        user_id: str,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        """Create a named project and its ordered repository rows atomically."""
        trimmed = trimmed_project_name(name)
        project_id = new_project_id()
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO agent_projects (id, user_id, name, normalized_name, revision)
                    VALUES ($1, $2, $3, lower(btrim($3)), 1)
                    """,
                    project_id,
                    user_id,
                    trimmed,
                )
                await _write_project_repos(
                    conn, project_id=project_id, user_id=user_id, repositories=repositories
                )
                row = await conn.fetchrow(
                    f"{_PROJECT_SELECT} WHERE p.user_id = $1 AND p.id = $2", user_id, project_id
                )
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name == "uq_agent_projects_active_name":
                raise ProjectNameTaken(f"A project named {trimmed!r} already exists.") from None
            raise
        assert row is not None
        return _decode_project(row)

    async def update_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        expected_revision: int,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        """Replace a named project's name and repositories under optimistic revision check."""
        trimmed = trimmed_project_name(name)
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                # Not ``FOR UPDATE``: a Fork that holds a sandbox's marker reads this row for the
                # foreign key of its conversation, while a rename waits for the marker.
                existing = await conn.fetchrow(
                    "SELECT revision, deleted_at, name FROM agent_projects "
                    "WHERE id = $1 AND user_id = $2 FOR NO KEY UPDATE",
                    project_id,
                    user_id,
                )
                if existing is None or existing["deleted_at"] is not None:
                    raise ProjectNotFound("Project not found.")
                current_rev = int(existing["revision"])
                if current_rev != expected_revision:
                    raise ProjectConflict(
                        "This project changed since you opened it.", current_revision=current_rev
                    )
                await conn.execute(
                    """
                    UPDATE agent_projects
                    SET name = $3, normalized_name = lower(btrim($3)), revision = revision + 1, updated_at = NOW()
                    WHERE id = $1 AND user_id = $2
                    """,
                    project_id,
                    user_id,
                    trimmed,
                )
                await _write_project_repos(
                    conn, project_id=project_id, user_id=user_id, repositories=repositories
                )
                row = await conn.fetchrow(
                    f"{_PROJECT_SELECT} WHERE p.user_id = $1 AND p.id = $2", user_id, project_id
                )
                if existing["name"] != trimmed:
                    await _mark_admin_sandboxes(conn, project_id)
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name == "uq_agent_projects_active_name":
                raise ProjectNameTaken(f"A project named {trimmed!r} already exists.") from None
            raise
        assert row is not None
        return _decode_project(row)

    async def delete_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        conversations_action: ProjectConversationsAction = "keep",
    ) -> dict[str, Any]:
        """Soft-delete a named project and optionally archive or delete its conversations.

        ``affected_conversations`` counts the main ones this archived or deleted.

        Raises:
            ProjectNotFound: The owner has no active project of this id.
            SelectedSessionForking: A conversation to delete is in an unfinished Fork.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            # Not ``FOR UPDATE``: a Fork and an agent saving a memory hold a conversation or a
            # turn of the project while their foreign keys read its row, and would deadlock.
            existing = await conn.fetchrow(
                "SELECT id, deleted_at FROM agent_projects "
                "WHERE id = $1 AND user_id = $2 FOR NO KEY UPDATE",
                project_id,
                user_id,
            )
            if existing is None or existing["deleted_at"] is not None:
                raise ProjectNotFound("Project not found.")
            await conn.execute(
                """
                UPDATE agent_projects
                SET deleted_at = NOW(), revision = revision + 1, updated_at = NOW()
                WHERE id = $1 AND user_id = $2
                """,
                project_id,
                user_id,
            )
            await conn.execute(
                """
                UPDATE agent_environments
                SET archived_at = NOW(), updated_at = NOW()
                WHERE user_id = $1 AND project_id = $2 AND archived_at IS NULL
                """,
                user_id,
                project_id,
            )
            selected: list[str] = []
            ended = EndedResidencies()
            if conversations_action != "keep":
                selected, locked = await _lock_project_conversations(
                    conn,
                    user_id=user_id,
                    project_id=project_id,
                    archived_too=conversations_action == "delete",
                )
                if conversations_action == "archive":
                    await set_archived(conn, locked, user_id, archived=True)
                else:
                    ended = await delete_conversations(conn, locked, user_id)
        return {
            "project_id": project_id,
            "conversations_action": conversations_action,
            "affected_conversations": len(selected),
            "released_residencies": ended.released,
            "stopping_turns": ended.stopping,
        }

    async def record_thread_repository_bases(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        repository_bases: Sequence[tuple[str, str]],
    ) -> bool:
        """Fill unset ``base_sha`` values on ``agent_thread_repositories`` under the live attempt fence."""
        if not repository_bases:
            return True
        payload = json.dumps([{"repo": repo, "base_sha": sha} for repo, sha in repository_bases])
        async with self._pool.acquire() as conn, conn.transaction():
            fenced = await conn.fetchrow(
                f"""
                SELECT j.thread_id
                FROM agent_jobs j
                JOIN agent_attempts a ON a.job_id = j.id
                WHERE j.id = $1 AND j.state = 'running' AND {leased_attempt_sql("$2", "$3")}
                FOR NO KEY UPDATE OF j
                """,
                job_id,
                attempt_id,
                lease_generation,
            )
            if fenced is None:
                return False
            await conn.execute(
                """
                UPDATE agent_thread_repositories tr
                SET base_sha = COALESCE(tr.base_sha, incoming.base_sha)
                FROM jsonb_to_recordset($2::jsonb) AS incoming(repo text, base_sha text)
                WHERE tr.thread_id = $1 AND lower(tr.repo) = lower(incoming.repo)
                """,
                str(fenced["thread_id"]),
                payload,
            )
        return True

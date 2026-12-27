"""Postgres implementation of the named multi-repository projects port."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

import asyncpg

from cloud_agent.domain.conversation_refusals import SelectedSessionForking
from cloud_agent.domain.ids import new_project_id
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_ARCHIVED
from cloud_agent.domain.projects import (
    ProjectConflict,
    ProjectNameTaken,
    ProjectNotFound,
    ResolvedProjectRepository,
    normalize_project_name,
)
from cloud_agent.ports.projects import ProjectConversationsAction, ProjectRepository
from cloud_agent.ports.residency import EndedResidencies
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import CANCEL_QUEUED_GOAL_ROUNDS_SQL, PAUSE_GOALS_SQL
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.residency_ends import end_residencies
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.sandbox import lock_memberships

if TYPE_CHECKING:
    from collections.abc import Sequence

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


async def _archive_project_threads(
    conn: asyncpg.Connection, *, thread_ids: list[str], user_id: str
) -> int:
    if not thread_ids:
        return 0
    rows = await conn.fetch(
        """
        UPDATE agent_threads
        SET archived_at = COALESCE(archived_at, NOW()), updated_at = NOW()
        WHERE user_id = $2 AND deleted_at IS NULL
          AND (id = ANY($1::text[]) OR side_chat_of = ANY($1::text[]))
        RETURNING id, side_chat_of
        """,
        thread_ids,
        user_id,
    )
    affected = [str(row["id"]) for row in rows]
    if affected:
        await conn.execute(
            PAUSE_GOALS_SQL,
            affected,
            "archived",
            "the conversation was archived; resume the goal to continue it",
        )
        await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, affected)
        await conn.execute(PAUSE_QUEUE_SQL, affected, QUEUE_PAUSED_ARCHIVED)
    return sum(1 for row in rows if row["side_chat_of"] is None)


async def _delete_project_threads(
    conn: asyncpg.Connection, *, thread_ids: list[str], user_id: str
) -> tuple[int, EndedResidencies]:
    if not thread_ids:
        return 0, EndedResidencies()
    locked = await conn.fetch(
        """
        SELECT id, side_chat_of FROM agent_threads
        WHERE user_id = $2 AND deleted_at IS NULL
          AND (id = ANY($1::text[]) OR side_chat_of = ANY($1::text[]))
        ORDER BY id FOR NO KEY UPDATE
        """,
        thread_ids,
        user_id,
    )
    all_ids = [str(row["id"]) for row in locked]
    if not all_ids:
        return 0, EndedResidencies()
    forking = await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1 FROM agent_session_forks
            WHERE (source_thread_id = ANY($1::text[]) OR target_thread_id = ANY($1::text[]))
              AND state IN ('preparing', 'materialized')
        ) OR EXISTS (
            SELECT 1 FROM agent_thread_sandbox_memberships
            WHERE thread_id = ANY($1::text[]) AND fork_operation_id IS NOT NULL
        )
        """,
        all_ids,
    )
    if forking:
        raise SelectedSessionForking
    await conn.execute(
        """
        UPDATE agent_jobs
        SET cancel_requested = TRUE,
            state = CASE WHEN state = 'queued' THEN 'cancelled' ELSE state END,
            detail = CASE WHEN state = 'queued' THEN 'conversation deleted by owner' ELSE detail END,
            updated_at = NOW()
        WHERE thread_id = ANY($1::text[]) AND state IN ('queued', 'running')
        """,
        all_ids,
    )
    await conn.execute(
        PAUSE_GOALS_SQL, all_ids, "user", "the conversation was deleted by its owner"
    )
    await conn.execute(
        "DELETE FROM agent_pending_messages WHERE thread_id = ANY($1::text[])", all_ids
    )
    await conn.execute(
        "DELETE FROM agent_job_attachments WHERE thread_id = ANY($1::text[])", all_ids
    )
    await lock_memberships(conn, all_ids)
    ended = await end_residencies(conn, all_ids)
    await conn.execute(
        "UPDATE agent_threads SET deleted_at = NOW(), updated_at = NOW() WHERE id = ANY($1::text[])",
        all_ids,
    )
    main_count = sum(1 for row in locked if row["side_chat_of"] is None)
    return main_count, ended


class PostgresProjectRepository(ProjectRepository):
    """Named project CRUD and frozen per-thread repository snapshots."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @override
    async def list_named_projects(self, *, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_PROJECT_SELECT} WHERE p.user_id = $1 AND p.deleted_at IS NULL "
                "ORDER BY COALESCE(stats.last_activity_at, p.updated_at) DESC, p.id DESC",
                user_id,
            )
        return [_decode_project(row) for row in rows]

    @override
    async def get_named_project(
        self, *, user_id: str, project_id: str, include_deleted: bool = False
    ) -> dict[str, Any] | None:
        clause = "" if include_deleted else " AND p.deleted_at IS NULL"
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"{_PROJECT_SELECT} WHERE p.user_id = $1 AND p.id = $2{clause}",
                user_id,
                project_id,
            )
        return _decode_project(row) if row is not None else None

    @override
    async def create_named_project(
        self,
        *,
        user_id: str,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        trimmed, normalized = normalize_project_name(name)
        project_id = new_project_id()
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO agent_projects (id, user_id, name, normalized_name, revision)
                    VALUES ($1, $2, $3, $4, 1)
                    """,
                    project_id,
                    user_id,
                    trimmed,
                    normalized,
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

    @override
    async def update_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        expected_revision: int,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        trimmed, normalized = normalize_project_name(name)
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                existing = await conn.fetchrow(
                    "SELECT revision, deleted_at FROM agent_projects "
                    "WHERE id = $1 AND user_id = $2 FOR UPDATE",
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
                    SET name = $3, normalized_name = $4, revision = revision + 1, updated_at = NOW()
                    WHERE id = $1 AND user_id = $2
                    """,
                    project_id,
                    user_id,
                    trimmed,
                    normalized,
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

    @override
    async def delete_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        conversations_action: ProjectConversationsAction = "keep",
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            existing = await conn.fetchrow(
                "SELECT id, deleted_at FROM agent_projects "
                "WHERE id = $1 AND user_id = $2 FOR UPDATE",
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
            thread_rows = await conn.fetch(
                """
                SELECT id FROM agent_threads
                WHERE user_id = $1 AND project_id = $2
                  AND deleted_at IS NULL AND side_chat_of IS NULL
                ORDER BY id
                """,
                user_id,
                project_id,
            )
            main_thread_ids = [str(row["id"]) for row in thread_rows]
            affected_count = 0
            ended = EndedResidencies()
            if conversations_action == "archive":
                affected_count = await _archive_project_threads(
                    conn, thread_ids=main_thread_ids, user_id=user_id
                )
            elif conversations_action == "delete":
                affected_count, ended = await _delete_project_threads(
                    conn, thread_ids=main_thread_ids, user_id=user_id
                )
        return {
            "project_id": project_id,
            "conversations_action": conversations_action,
            "affected_conversations": affected_count,
            "released_residencies": ended.released,
            "stopping_turns": ended.stopping,
        }

    @override
    async def list_thread_repositories(self, *, thread_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT repo, mount_path, base_sha, ordinal
                FROM agent_thread_repositories
                WHERE thread_id = $1
                ORDER BY ordinal
                """,
                thread_id,
            )
        return [dict(row) for row in rows]

    @override
    async def record_thread_repository_bases(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        repository_bases: Sequence[tuple[str, str]],
    ) -> bool:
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

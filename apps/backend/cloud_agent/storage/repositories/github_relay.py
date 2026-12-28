"""Postgres implementation of the GitHub relay port."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.ports.github_relay import GitHubRelayRepository
from cloud_agent.storage._sql.fences import RESIDENCY_CALLER_FROM, live_residency_caller_sql

if TYPE_CHECKING:
    from typing import Any

    import asyncpg


class PostgresGitHubRelayRepository(GitHubRelayRepository):
    """The GitHub relay's caller fence and pull request record."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def resolve_github_caller(
        self, *, thread_id: str, residency_generation: int
    ) -> dict[str, Any] | None:
        # One statement holds both halves the MCP relay checks in two
        # (``resolve_residency_attempt``, then ``resolve_model_credential``). A
        # GitHub request is a single forwarded call, so the relay reads the fence
        # again only when the body it checks first was slow to arrive. Both relays
        # build their fence from the same fragments
        # (:mod:`cloud_agent.storage._sql.fences`).
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT j.id AS job_id, a.id AS attempt_id, j.thread_id, j.user_id, t.repo,
                       CASE
                           WHEN t.repo IS NOT NULL THEN ARRAY[t.repo]
                           WHEN t.project_id IS NOT NULL THEN ARRAY(
                               SELECT tr.repo
                               FROM agent_thread_repositories tr
                               WHERE tr.thread_id = t.id
                               ORDER BY tr.ordinal
                           )
                           ELSE ARRAY[]::text[]
                       END AS repos
                FROM {RESIDENCY_CALLER_FROM}
                WHERE {live_residency_caller_sql("$1", "$2")}
                """,
                thread_id,
                residency_generation,
            )
        if row is None:
            return None
        result = dict(row)
        raw_repos = tuple(result.pop("repos", None) or ())
        if result.get("repo") is None and raw_repos:
            result["repos"] = raw_repos
        return result

    @override
    async def record_pull_request(
        self,
        *,
        thread_id: str,
        job_id: str,
        user_id: str,
        repo: str,
        number: int,
        url: str,
        head_ref: str,
        base_ref: str,
        draft: bool,
    ) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            # The conversation before its turn: a trigger writes its activity time.
            await conn.execute(
                "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id
            )
            await conn.execute(
                """
                INSERT INTO agent_thread_pull_requests
                    (thread_id, repo, number, url, job_id, user_id, head_ref, base_ref, draft)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                ON CONFLICT (thread_id, repo, number) DO NOTHING
                """,
                thread_id,
                repo,
                number,
                url,
                job_id,
                user_id,
                head_ref,
                base_ref,
                draft,
            )
            await conn.execute(
                """
                UPDATE agent_jobs SET published_pr_url = $2, updated_at = NOW()
                WHERE id = $1 AND thread_id = $3 AND published_pr_url IS NULL
                """,
                job_id,
                url,
                thread_id,
            )

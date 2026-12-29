"""What the GitHub relay reads and writes.

Two operations: resolving a residency's placeholder to the running turn it
speaks for, and recording a pull request GitHub created through the relay.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage._sql.fences import RESIDENCY_CALLER_FROM, live_residency_caller_sql

if TYPE_CHECKING:
    from typing import Any

    import asyncpg


class PostgresGitHubRelayRepository:
    """The GitHub relay's caller fence and pull request record."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def resolve_github_caller(
        self, *, thread_id: str, residency_generation: int
    ) -> dict[str, Any] | None:
        """Name the running turn a residency's GitHub placeholder speaks for.

        Returns ``{"job_id", "attempt_id", "thread_id", "user_id", "repo"}``,
        and ``repos`` for a chat with a project's repositories instead of one,
        only while that residency generation is the chat's hot, unexpired one;
        its admitted attempt is the job's current, running, leased attempt on
        the membership's own host; the job is running and not asked to stop;
        and that host is still enrolled. Anything else is ``None``, so Stop,
        a superseded attempt, a rotated residency or a removed host leave the
        placeholder buying nothing.
        """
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
        """Record a pull request GitHub created for this conversation.

        Idempotent per ``(thread_id, repo, number)``: a retried creation, or
        the same pull request reported twice, keeps the first record. The turn
        that opened it names it as its ``published_pr_url``, which keeps the
        first pull request that turn opened; writing it bumps the job's
        revision, which is what tells the owner's open tabs to read it.
        """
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

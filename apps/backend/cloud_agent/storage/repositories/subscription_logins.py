"""PostgreSQL storage for owners' own vendor sign-ins kept across their chats.

One row per owner and agent in ``agent_subscription_logins``: the login file
encrypted by the caller, its SHA-256, or neither for a sign-in its owner
forgot. A host's copy is heard only from the attempt holding its job's live
lease, and replaces the kept one only from the base it names
(:meth:`PostgresSubscriptionLoginRepository.keep_login`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent_shared.subscriptions import subscription_source_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    import asyncpg

    from cloud_agent.ports.subscription_logins import KeepOutcome


class PostgresSubscriptionLoginRepository:
    """Kept sign-ins in ``agent_subscription_logins``."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def kept_login(self, *, user_id: str, runtime: str) -> dict[str, Any] | None:
        """The owner's row for ``runtime``, or ``None`` when nothing was ever kept for them."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT login_ciphertext, login_digest, updated_at "
                "FROM agent_subscription_logins WHERE user_id = $1 AND runtime = $2",
                user_id,
                runtime,
            )
        return None if row is None else dict(row)

    async def keep_login(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str,
        ciphertext: str,
        digest: str,
        base_digest: str | None,
    ) -> KeepOutcome:
        """Store a chat's login for its job's owner, from the base the host names."""
        async with self._pool.acquire() as conn, conn.transaction():
            # The attempt share-locked: a supersession or finish, which
            # updates its row, waits for the write below or is seen here.
            job = await conn.fetchrow(
                f"""
                SELECT t.user_id, j.model_connection_id
                FROM agent_attempts a
                JOIN agent_jobs j ON j.id = a.job_id
                JOIN agent_threads t ON t.id = j.thread_id
                WHERE {leased_attempt_sql("$2", "$3")}
                  AND j.id = $1 AND j.current_attempt_id = a.id AND j.state = 'running'
                  AND {LIVE_ATTEMPT_HOST}
                FOR SHARE OF a
                """,
                job_id,
                attempt_id,
                lease_generation,
            )
            if job is None:
                return "lease_lost"
            if job["model_connection_id"] != subscription_source_id(runtime):
                return "not_subscription"
            # A chat with no base holds no kept sign-in, so what it sends is
            # its own new one; any other replaces only the one it is based on.
            # A forgotten row's digest is NULL, which no base equals.
            kept = await conn.fetchval(
                """
                INSERT INTO agent_subscription_logins AS kept
                    (user_id, runtime, login_ciphertext, login_digest)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (user_id, runtime) DO UPDATE
                    SET login_ciphertext = EXCLUDED.login_ciphertext,
                        login_digest = EXCLUDED.login_digest,
                        updated_at = NOW()
                    WHERE $5::text IS NULL OR kept.login_digest = $5::text
                RETURNING TRUE
                """,
                job["user_id"],
                runtime,
                ciphertext,
                digest,
                base_digest,
            )
        return "kept" if kept else "conflict"

    async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
        """Each agent the owner has a kept sign-in to, by ``runtime``, with ``updated_at``."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT runtime, updated_at FROM agent_subscription_logins "
                "WHERE user_id = $1 AND login_ciphertext IS NOT NULL ORDER BY runtime",
                user_id,
            )
        return [dict(row) for row in rows]

    async def forget_login(self, *, user_id: str, runtime: str) -> bool:
        """Forget the owner's kept sign-in, leaving its tombstone; ``False`` when none was kept."""
        async with self._pool.acquire() as conn:
            forgotten = await conn.fetchval(
                "UPDATE agent_subscription_logins "
                "SET login_ciphertext = NULL, login_digest = NULL, updated_at = NOW() "
                "WHERE user_id = $1 AND runtime = $2 AND login_ciphertext IS NOT NULL "
                "RETURNING TRUE",
                user_id,
                runtime,
            )
        return bool(forgotten)

    async def purge_logins(self, *, runtimes: Sequence[str]) -> int:
        """Forget every owner's kept sign-in to these agents, as Forget does; how many.

        Each row stays as its owner's tombstone. Deleted, it would let a chat
        still holding a copy keep it again once keeping is back on, a copy its
        owner may have forgotten.
        """
        if not runtimes:
            return 0
        async with self._pool.acquire() as conn:
            status = await conn.execute(
                "UPDATE agent_subscription_logins "
                "SET login_ciphertext = NULL, login_digest = NULL, updated_at = NOW() "
                "WHERE runtime = ANY($1::text[]) AND login_ciphertext IS NOT NULL",
                list(runtimes),
            )
        return int(status.rsplit(" ", 1)[-1])


__all__ = ["PostgresSubscriptionLoginRepository"]

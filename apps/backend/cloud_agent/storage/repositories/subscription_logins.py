"""PostgreSQL storage for owners' own vendor sign-ins kept across their chats.

One row per owner and agent in ``agent_subscription_logins``: the login file
encrypted by the caller, its SHA-256, or neither for a sign-in its owner
forgot, and the SHA-256s of the copies it held before. A host's copy is
heard only from the attempt holding its job's live lease, while the stored
settings keep the agent's sign-ins, and replaces the kept one only from the
base it names
(:meth:`PostgresSubscriptionLoginRepository.keep_login`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.subscriptions import keep_key
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.subscription_logins import REMEMBERED_COPIES, forget_sql
from cloud_agent_shared.subscriptions import subscription_source_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    import asyncpg

    from cloud_agent.ports.subscription_logins import KeepOutcome

# Whether the stored settings keep ``runtime``'s sign-ins, share-locked: a
# settings save takes the row FOR UPDATE, so it waits for a keep in flight,
# and a keep waits for a save in flight and then reads what it saved. The
# purge that follows a save that turned keeping off therefore sees every copy
# kept before it, and no copy is kept after it.
_KEEPING = (
    "SELECT COALESCE((\"values\" -> $1) = 'true'::jsonb, FALSE) "
    "FROM agent_settings WHERE id = TRUE FOR SHARE"
)

_LOCKED_ROW = (
    "SELECT login_digest, previous_digests FROM agent_subscription_logins "
    "WHERE user_id = $1 AND runtime = $2 FOR UPDATE"
)


async def _keep_copy(
    conn: Any,
    *,
    user_id: str,
    runtime: str,
    ciphertext: str,
    digest: str,
    base_digest: str | None,
) -> KeepOutcome:
    """Decide a chat's copy against the owner's row, locked, as ``keep_login`` says."""
    row = await conn.fetchrow(_LOCKED_ROW, user_id, runtime)
    if row is None:
        inserted = await conn.fetchval(
            "INSERT INTO agent_subscription_logins "
            "(user_id, runtime, login_ciphertext, login_digest) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (user_id, runtime) DO NOTHING RETURNING TRUE",
            user_id,
            runtime,
            ciphertext,
            digest,
        )
        if inserted:
            return "kept"
        # Another chat's first copy was stored meanwhile: decided against it.
        row = await conn.fetchrow(_LOCKED_ROW, user_id, runtime)
        if row is None:
            return "conflict"
    current = row["login_digest"]
    if digest != current:
        if digest in row["previous_digests"]:
            # Held before, and since replaced or forgotten: a chat whose
            # marker was not written gives it again. It changes nothing; the
            # chat marks it, and its next start restores or drops it.
            return "kept"
        if base_digest is not None and base_digest != current:
            return "conflict"
    # A new sign-in, a refresh of the kept one, or the kept one again, which
    # is stored again (under the current key, where it changed).
    await conn.execute(
        """
        UPDATE agent_subscription_logins
        SET login_ciphertext = $3,
            login_digest = $4,
            previous_digests = CASE
                WHEN login_digest IS NULL OR login_digest = $4 THEN previous_digests
                ELSE (ARRAY[login_digest] || previous_digests)[1:$5::int]
            END,
            updated_at = NOW()
        WHERE user_id = $1 AND runtime = $2
        """,
        user_id,
        runtime,
        ciphertext,
        digest,
        REMEMBERED_COPIES,
    )
    return "kept"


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
            # The caller read the switch from its own settings snapshot, which
            # another replica's save may have turned off since: the stored
            # settings decide, or a keep racing that save would write a copy
            # over the tombstone its purge just left.
            if not await conn.fetchval(_KEEPING, keep_key(runtime)):
                return "off"
            # A chat with no base holds no kept sign-in, so what it sends is
            # its own new one; any other replaces only the one it is based on.
            # A forgotten row's digest is NULL, which no base equals.
            return await _keep_copy(
                conn,
                user_id=job["user_id"],
                runtime=runtime,
                ciphertext=ciphertext,
                digest=digest,
                base_digest=base_digest,
            )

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
            # The copy goes; its SHA-256 is remembered, so the same file
            # given again by a chat changes nothing.
            forgotten = await conn.fetchval(
                f"UPDATE agent_subscription_logins {forget_sql('$3')} "
                "WHERE user_id = $1 AND runtime = $2 AND login_ciphertext IS NOT NULL "
                "RETURNING TRUE",
                user_id,
                runtime,
                REMEMBERED_COPIES,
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
                f"UPDATE agent_subscription_logins {forget_sql('$2')} "
                "WHERE runtime = ANY($1::text[]) AND login_ciphertext IS NOT NULL",
                list(runtimes),
                REMEMBERED_COPIES,
            )
        return int(status.rsplit(" ", 1)[-1])


__all__ = ["PostgresSubscriptionLoginRepository"]

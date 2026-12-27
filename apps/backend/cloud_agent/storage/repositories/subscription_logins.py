"""PostgreSQL storage for owners' own vendor sign-ins kept across their chats.

One row per owner and agent: the login file encrypted by the caller and its SHA-256, neither for a
sign-in its owner forgot, the SHA-256s of the copies it held before, and when its owner last signed
in or forgot.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.kept_logins import decide_copy
from cloud_agent.ports.change_wakes import WORK_CHANNEL
from cloud_agent.ports.subscription_logins import SubscriptionLoginRepository
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.host_slots import hold_sign_in_slot
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.subscription_logins import forget_sql
from cloud_agent_shared.kept_logins import REMEMBERED_COPIES
from cloud_agent_shared.subscriptions import subscription_source_id

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.ports.subscription_logins import KeepOutcome

_LOCKED_ROW = (
    "SELECT login_digest, previous_digests, signed_in_at FROM agent_subscription_logins "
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
    signed_in_at: int | None,
) -> KeepOutcome:
    """Decide a chat's copy against the owner's row, locked, as ``keep_login`` says."""
    row = await conn.fetchrow(_LOCKED_ROW, user_id, runtime)
    if row is None:
        inserted = await conn.fetchval(
            "INSERT INTO agent_subscription_logins "
            "(user_id, runtime, login_ciphertext, login_digest, signed_in_at) "
            "VALUES ($1, $2, $3, $4, LEAST(to_timestamp($5::bigint), NOW())) "
            "ON CONFLICT (user_id, runtime) DO NOTHING RETURNING TRUE",
            user_id,
            runtime,
            ciphertext,
            digest,
            signed_in_at,
        )
        if inserted:
            return "kept"
        # Another chat's first copy was stored meanwhile: decided against it.
        row = await conn.fetchrow(_LOCKED_ROW, user_id, runtime)
        if row is None:
            return "conflict"
    decision = decide_copy(
        current=row["login_digest"],
        previous=row["previous_digests"],
        last_signed_in_at=int(row["signed_in_at"].timestamp()),
        digest=digest,
        base=base_digest,
        signed_in_at=signed_in_at,
    )
    if decision == "conflict":
        return "conflict"
    if decision == "unchanged":
        # A chat gives it again. It marks the copy, and its next start restores or drops it.
        return "kept"
    if decision == "superseded":
        # Remembered, so the chat that holds it takes the newer one, or drops it.
        await conn.execute(
            "UPDATE agent_subscription_logins "
            "SET previous_digests = (ARRAY[$3::text] || previous_digests)[1:$4::int] "
            "WHERE user_id = $1 AND runtime = $2",
            user_id,
            runtime,
            base_digest or digest,
            REMEMBERED_COPIES,
        )
        return "conflict"
    # A new sign-in, a refresh, or the kept one again under a key that may have changed.
    await conn.execute(
        """
        UPDATE agent_subscription_logins
        SET login_ciphertext = $3,
            login_digest = $4,
            previous_digests = CASE
                WHEN login_digest IS NULL OR login_digest = $4 THEN previous_digests
                ELSE (ARRAY[login_digest] || previous_digests)[1:$5::int]
            END,
            signed_in_at = LEAST(COALESCE(to_timestamp($6::bigint), signed_in_at), NOW()),
            updated_at = NOW()
        WHERE user_id = $1 AND runtime = $2
        """,
        user_id,
        runtime,
        ciphertext,
        digest,
        REMEMBERED_COPIES,
        signed_in_at if decision == "signed_in" else None,
    )
    return "kept"


class PostgresSubscriptionLoginRepository(SubscriptionLoginRepository):
    """Kept sign-ins in ``agent_subscription_logins``."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @override
    async def kept_login(self, *, user_id: str, runtime: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT login_ciphertext, login_digest, previous_digests, signed_in_at, updated_at "
                "FROM agent_subscription_logins WHERE user_id = $1 AND runtime = $2",
                user_id,
                runtime,
            )
        return None if row is None else dict(row)

    @override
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
        signed_in_at: int | None,
    ) -> KeepOutcome:
        async with self._pool.acquire() as conn, conn.transaction():
            # Share-locked: a supersession or finish waits for the write below or is seen here.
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
            return await _keep_copy(
                conn,
                user_id=job["user_id"],
                runtime=runtime,
                ciphertext=ciphertext,
                digest=digest,
                base_digest=base_digest,
                signed_in_at=signed_in_at,
            )

    @override
    async def keep_owner_login(
        self,
        *,
        user_id: str,
        job_id: str | None = None,
        runtime: str,
        ciphertext: str,
        digest: str,
        signed_in_at: int,
    ) -> KeepOutcome:
        async with self._pool.acquire() as conn, conn.transaction():
            if job_id is not None:
                job = await conn.fetchrow(
                    """
                    SELECT j.model_connection_id
                    FROM agent_jobs j
                    JOIN agent_threads t ON t.id = j.thread_id
                    WHERE j.id = $1 AND t.user_id = $2
                    """,
                    job_id,
                    user_id,
                )
                if job is None:
                    return "lease_lost"
                if job["model_connection_id"] != subscription_source_id(runtime):
                    return "not_subscription"
            return await _keep_copy(
                conn,
                user_id=user_id,
                runtime=runtime,
                ciphertext=ciphertext,
                digest=digest,
                base_digest=None,
                signed_in_at=signed_in_at,
            )

    @override
    async def hold_sign_in_slot(self, *, slot_id: str, host: str, max_s: float) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            return await hold_sign_in_slot(conn, slot_id=slot_id, host=host, max_s=max_s)

    @override
    async def release_sign_in_slot(self, *, slot_id: str) -> None:
        async with self._pool.acquire() as conn:
            # Named, the host claims at once a turn that waited for this slot.
            await conn.execute(
                "WITH gone AS (DELETE FROM agent_sign_in_slots WHERE id = $1 RETURNING host) "
                "SELECT pg_notify($2, host) FROM gone",
                slot_id,
                WORK_CHANNEL,
            )

    @override
    async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT runtime FROM agent_subscription_logins "
                "WHERE user_id = $1 AND login_ciphertext IS NOT NULL ORDER BY runtime",
                user_id,
            )
        return [dict(row) for row in rows]

    @override
    async def forget_login(self, *, user_id: str, runtime: str) -> bool:
        async with self._pool.acquire() as conn:
            # Its SHA-256 is remembered, so the same file given again changes nothing.
            forgotten = await conn.fetchval(
                f"UPDATE agent_subscription_logins {forget_sql('$3')} "
                "WHERE user_id = $1 AND runtime = $2 AND login_ciphertext IS NOT NULL "
                "RETURNING TRUE",
                user_id,
                runtime,
                REMEMBERED_COPIES,
            )
        return bool(forgotten)

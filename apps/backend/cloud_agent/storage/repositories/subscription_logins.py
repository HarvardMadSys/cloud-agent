"""PostgreSQL storage for owners' own vendor sign-ins kept across their chats.

One row per owner and agent: the login file encrypted by the caller and its SHA-256, neither for a
sign-in its owner forgot, and the SHA-256s of the copies it held before.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

from cloud_agent.ports.subscription_logins import SubscriptionLoginRepository
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.subscription_logins import REMEMBERED_COPIES, forget_sql
from cloud_agent_shared.subscription_snapshots import (
    MAX_SNAPSHOT_WINDOWS,
    merge_quota_windows,
    parse_rate_limit_snapshot,
)
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS, subscription_source_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    import asyncpg

    from cloud_agent.ports.subscription_logins import KeepOutcome

_LOCKED_ROW = (
    "SELECT login_digest, previous_digests FROM agent_subscription_logins "
    "WHERE user_id = $1 AND runtime = $2 FOR UPDATE"
)
_LOCKED_SNAPSHOT = (
    "SELECT account_label, plan_tier, windows_json FROM agent_subscription_snapshots "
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
            # Held before, and since replaced or forgotten: a chat gives it again. It changes
            # nothing; the chat marks it, and its next start restores or drops it.
            return "kept"
        if base_digest is not None and base_digest != current:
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


async def _leased_subscription_job(
    conn: Any,
    *,
    job_id: str,
    attempt_id: int,
    lease_generation: int,
    runtime: str | None,
) -> dict[str, str] | None:
    """Resolve ``(user_id, runtime)`` for a live leased attempt running on a subscription."""
    job = await conn.fetchrow(
        f"""
        SELECT t.user_id, j.runtime, j.model_connection_id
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
        return None
    job_runtime = str(job["runtime"])
    if runtime is not None and job_runtime != runtime:
        return None
    if job_runtime not in SUBSCRIPTION_VENDORS:
        return None
    if job["model_connection_id"] != subscription_source_id(job_runtime):
        return None
    return {"user_id": str(job["user_id"]), "runtime": job_runtime}


async def _upsert_snapshot_row(
    conn: Any,
    *,
    user_id: str,
    runtime: str,
    account_label: str | None,
    plan_tier: str | None,
    windows: Sequence[dict[str, Any]] | None,
    merge_windows: bool,
) -> None:
    """Insert or update one owner+runtime row in ``agent_subscription_snapshots``."""
    existing = await conn.fetchrow(_LOCKED_SNAPSHOT, user_id, runtime)
    if existing is None:
        initial_windows = (
            [dict(item) for item in windows[:MAX_SNAPSHOT_WINDOWS]] if windows is not None else []
        )
        inserted = await conn.fetchval(
            "INSERT INTO agent_subscription_snapshots "
            "(user_id, runtime, account_label, plan_tier, windows_json, updated_at) "
            "VALUES ($1, $2, $3, $4, $5::jsonb, NOW()) "
            "ON CONFLICT (user_id, runtime) DO NOTHING RETURNING TRUE",
            user_id,
            runtime,
            account_label,
            plan_tier,
            json.dumps(initial_windows),
        )
        if inserted:
            return
        existing = await conn.fetchrow(_LOCKED_SNAPSHOT, user_id, runtime)
        if existing is None:
            return

    prev_label: str | None = existing["account_label"]
    prev_plan: str | None = existing["plan_tier"]
    prev_windows_raw = load_json(existing["windows_json"])
    prev_windows: list[dict[str, Any]] = (
        [item for item in prev_windows_raw if isinstance(item, dict)]
        if isinstance(prev_windows_raw, list)
        else []
    )
    account_changed = (
        account_label is not None and prev_label is not None and account_label != prev_label
    )
    next_label = account_label if account_label is not None else prev_label
    next_plan = plan_tier if plan_tier is not None else (None if account_changed else prev_plan)
    if windows is None:
        next_windows = [] if account_changed else prev_windows
    elif merge_windows and not account_changed:
        next_windows = merge_quota_windows(prev_windows, windows)
    else:
        next_windows = [dict(item) for item in windows[:MAX_SNAPSHOT_WINDOWS]]

    await conn.execute(
        """
        UPDATE agent_subscription_snapshots
        SET account_label = $3,
            plan_tier = $4,
            windows_json = $5::jsonb,
            updated_at = NOW()
        WHERE user_id = $1 AND runtime = $2
        """,
        user_id,
        runtime,
        next_label,
        next_plan,
        json.dumps(next_windows),
    )


class PostgresSubscriptionLoginRepository(SubscriptionLoginRepository):
    """Kept sign-ins in ``agent_subscription_logins``."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @override
    async def kept_login(self, *, user_id: str, runtime: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT login_ciphertext, login_digest, updated_at "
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
            # A chat with no base sends its own new sign-in; any other replaces only the one it
            # is based on. A forgotten row's digest is NULL, which no base equals.
            return await _keep_copy(
                conn,
                user_id=job["user_id"],
                runtime=runtime,
                ciphertext=ciphertext,
                digest=digest,
                base_digest=base_digest,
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
        async with self._pool.acquire() as conn, conn.transaction():
            # Its SHA-256 is remembered, so the same file given again changes nothing.
            forgotten = await conn.fetchval(
                f"UPDATE agent_subscription_logins {forget_sql('$3')} "
                "WHERE user_id = $1 AND runtime = $2 AND login_ciphertext IS NOT NULL "
                "RETURNING TRUE",
                user_id,
                runtime,
                REMEMBERED_COPIES,
            )
            if forgotten:
                await conn.execute(
                    "DELETE FROM agent_subscription_snapshots WHERE user_id = $1 AND runtime = $2",
                    user_id,
                    runtime,
                )
        return bool(forgotten)

    @override
    async def upsert_snapshot(
        self,
        *,
        user_id: str,
        runtime: str,
        account_label: str | None = None,
        plan_tier: str | None = None,
        windows: Sequence[dict[str, Any]] | None = None,
        merge_windows: bool = False,
    ) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await _upsert_snapshot_row(
                conn,
                user_id=user_id,
                runtime=runtime,
                account_label=account_label,
                plan_tier=plan_tier,
                windows=windows,
                merge_windows=merge_windows,
            )

    @override
    async def record_job_snapshot(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str | None = None,
        account_label: str | None = None,
        plan_tier: str | None = None,
        windows: Sequence[dict[str, Any]] | None = None,
        merge_windows: bool = False,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            job = await _leased_subscription_job(
                conn,
                job_id=job_id,
                attempt_id=attempt_id,
                lease_generation=lease_generation,
                runtime=runtime,
            )
            if job is None:
                return False
            await _upsert_snapshot_row(
                conn,
                user_id=job["user_id"],
                runtime=job["runtime"],
                account_label=account_label,
                plan_tier=plan_tier,
                windows=windows,
                merge_windows=merge_windows,
            )
            return True

    @override
    async def record_job_rate_limit(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        info: Any,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            job = await _leased_subscription_job(
                conn,
                job_id=job_id,
                attempt_id=attempt_id,
                lease_generation=lease_generation,
                runtime=None,
            )
            if job is None:
                return False
            parsed_windows, plan_tier, merge_windows = parse_rate_limit_snapshot(
                job["runtime"], info
            )
            if not parsed_windows and plan_tier is None:
                return False
            serialized = (
                [window.model_dump(mode="json") for window in parsed_windows]
                if parsed_windows
                else None
            )
            await _upsert_snapshot_row(
                conn,
                user_id=job["user_id"],
                runtime=job["runtime"],
                account_label=None,
                plan_tier=plan_tier,
                windows=serialized,
                merge_windows=merge_windows,
            )
            return True

    @override
    async def list_snapshots(self, *, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT runtime, account_label, plan_tier, windows_json, updated_at "
                "FROM agent_subscription_snapshots "
                "WHERE user_id = $1 ORDER BY runtime",
                user_id,
            )
        results: list[dict[str, Any]] = []
        for row in rows:
            raw_windows = load_json(row["windows_json"])
            windows = (
                [item for item in raw_windows if isinstance(item, dict)]
                if isinstance(raw_windows, list)
                else []
            )
            results.append(
                {
                    "runtime": row["runtime"],
                    "account_label": row["account_label"],
                    "plan_tier": row["plan_tier"],
                    "windows": windows,
                    "updated_at": row["updated_at"],
                }
            )
        return results

    @override
    async def delete_snapshot(self, *, user_id: str, runtime: str) -> bool:
        async with self._pool.acquire() as conn:
            deleted = await conn.fetchval(
                "DELETE FROM agent_subscription_snapshots "
                "WHERE user_id = $1 AND runtime = $2 RETURNING TRUE",
                user_id,
                runtime,
            )
        return bool(deleted)

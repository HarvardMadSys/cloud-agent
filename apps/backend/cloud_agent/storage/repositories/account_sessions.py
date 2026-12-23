"""Local sessions, and browsers that hold several signed-in accounts.

Each signed-in account has its own session row. The cookie names a *browser*: the accounts
signed in on it, each through its own session, and which one is active. Membership changes
lock the browser row, so concurrent tabs cannot leave its count or active account wrong.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.accounts import may_sign_in
from cloud_agent.ports.accounts import (
    BrowserAccount,
    BrowserFull,
    BrowserState,
    LocalAccountRepository,
)
from cloud_agent.storage._sql.local_accounts import (
    ACCOUNT_COLUMNS,
    ACCOUNT_FROM,
    lock_account_row,
    record,
)

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.domain.accounts import AccountRecord

_SESSION_LIVE = "(s.revoked_at IS NULL AND s.expires_at > NOW())"


async def _lock_browser(conn: Any, browser_id: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM agent_local_browser_sessions "
            "WHERE id = $1 AND revoked_at IS NULL AND expires_at > NOW() FOR UPDATE",
            browser_id,
        )
    )


class SessionsMixin(LocalAccountRepository):
    """Sessions and browsers; mixed into the local-account repository."""

    _pool: asyncpg.Pool

    @override
    async def create_session(
        self,
        *,
        session_id: str,
        account_id: str,
        token_hash: bytes,
        ttl_s: float,
        password_hash: str | None = None,
        phone: str | None = None,
        provider_key: str | None = None,
    ) -> AccountRecord | None:
        if sum(proof is not None for proof in (password_hash, phone, provider_key)) != 1:
            return None
        async with self._pool.acquire() as conn, conn.transaction():
            if not await lock_account_row(conn, account_id, mode="SHARE"):
                return None
            row = await conn.fetchrow(
                f"SELECT {ACCOUNT_COLUMNS}, c.password_hash {ACCOUNT_FROM} WHERE a.id = $1",
                account_id,
            )
            if row is None:
                return None
            if password_hash is not None and row["password_hash"] != password_hash:
                return None
            if phone is not None and row["phone"] != phone:
                return None
            if provider_key is not None and row["provider_key"] != provider_key:
                return None
            account = record(row)
            if not may_sign_in(account):
                return None
            await conn.execute(
                """
                INSERT INTO agent_local_sessions (id, account_id, token_hash, expires_at)
                VALUES ($1, $2, $3, NOW() + make_interval(secs => $4))
                """,
                session_id,
                account_id,
                token_hash,
                float(ttl_s),
            )
            await conn.execute(
                "DELETE FROM agent_local_sessions WHERE id IN ("
                "SELECT id FROM agent_local_sessions "
                "WHERE expires_at < NOW() - INTERVAL '1 day' LIMIT 100)"
            )
        # Outside the transaction: two sign-ins updating the row under their share locks
        # would deadlock.
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_accounts SET last_login_at = NOW() WHERE id = $1", account_id
            )
        return account

    @override
    async def revoke_session(self, token_hash: bytes, *, reason: str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_sessions SET revoked_at = NOW(), revoke_reason = $2 "
                "WHERE token_hash = $1 AND revoked_at IS NULL",
                token_hash,
                reason,
            )

    @override
    async def browser_state(self, token_hash: bytes) -> BrowserState | None:
        # One statement, since every signed-in request makes it. The members join on the outside,
        # so a browser that holds none still answers with one row, of NULLs. OFFSET 0 keeps each
        # account's read a lookup by id: merged into the outer joins, there are more of them than
        # the planner reorders, and it read every account.
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT browser.id AS browser_id, browser.active_account_id, "
                f"b.session_id, {_SESSION_LIVE} AS live, s.created_at AS session_started_at, "
                "account.* FROM agent_local_browser_sessions browser LEFT JOIN ("
                "agent_local_browser_accounts b "
                "JOIN agent_local_sessions s ON s.id = b.session_id "
                f"CROSS JOIN LATERAL (SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} "
                "WHERE a.id = b.account_id OFFSET 0) account"
                ") ON b.browser_id = browser.id "
                "WHERE browser.token_hash = $1 AND browser.revoked_at IS NULL "
                "AND browser.expires_at > NOW() ORDER BY b.added_at, account.id",
                token_hash,
            )
        if not rows:
            return None
        return BrowserState(
            id=rows[0]["browser_id"],
            active_account_id=rows[0]["active_account_id"],
            accounts=[
                BrowserAccount(
                    account=record(row),
                    session_id=row["session_id"],
                    session_live=row["live"],
                    session_started_at=row["session_started_at"],
                )
                for row in rows
                if row["session_id"] is not None
            ],
        )

    @override
    async def create_browser(self, *, browser_id: str, token_hash: bytes, ttl_s: float) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_local_browser_sessions (id, token_hash, expires_at) "
                "VALUES ($1, $2, NOW() + make_interval(secs => $3))",
                browser_id,
                token_hash,
                float(ttl_s),
            )
            await conn.execute(
                "DELETE FROM agent_local_browser_sessions WHERE id IN ("
                "SELECT id FROM agent_local_browser_sessions "
                "WHERE expires_at < NOW() - INTERVAL '1 day' LIMIT 100)"
            )

    @override
    async def attach_browser_account(
        self,
        *,
        browser_id: str,
        account_id: str,
        session_id: str,
        max_accounts: int,
        new_token_hash: bytes,
        ttl_s: float,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            # The account, the browser, then sessions: the order a deletion takes.
            if not await lock_account_row(conn, account_id, mode="SHARE"):
                return False
            if not await _lock_browser(conn, browser_id):
                return False
            others = await conn.fetchval(
                "SELECT count(*) FROM agent_local_browser_accounts "
                "WHERE browser_id = $1 AND account_id <> $2",
                browser_id,
                account_id,
            )
            if int(others) >= max_accounts:
                raise BrowserFull(max_accounts)
            await conn.execute(
                "UPDATE agent_local_sessions SET revoked_at = NOW(), revoke_reason = 'replaced' "
                "WHERE revoked_at IS NULL AND id = (SELECT session_id FROM "
                "agent_local_browser_accounts WHERE browser_id = $1 AND account_id = $2)",
                browser_id,
                account_id,
            )
            await conn.execute(
                """
                INSERT INTO agent_local_browser_accounts (browser_id, account_id, session_id)
                VALUES ($1, $2, $3)
                ON CONFLICT (browser_id, account_id)
                DO UPDATE SET session_id = EXCLUDED.session_id, added_at = NOW()
                """,
                browser_id,
                account_id,
                session_id,
            )
            # A new cookie value, so one planted before this sign-in no longer names it.
            await conn.execute(
                "UPDATE agent_local_browser_sessions SET active_account_id = $2, token_hash = $3, "
                "expires_at = GREATEST(expires_at, NOW() + make_interval(secs => $4)) "
                "WHERE id = $1",
                browser_id,
                account_id,
                new_token_hash,
                float(ttl_s),
            )
            return True

    @override
    async def set_browser_active(self, *, browser_id: str, account_id: str) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await _lock_browser(conn, browser_id):
                return False
            changed = await conn.fetchval(
                "UPDATE agent_local_browser_sessions SET active_account_id = $2 "
                "WHERE id = $1 AND EXISTS (SELECT 1 FROM agent_local_browser_accounts "
                "WHERE browser_id = $1 AND account_id = $2) RETURNING 1",
                browser_id,
                account_id,
            )
            return bool(changed)

    @override
    async def detach_browser_account(self, *, browser_id: str, account_id: str) -> int | None:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await _lock_browser(conn, browser_id):
                return None
            session_id = await conn.fetchval(
                "DELETE FROM agent_local_browser_accounts WHERE browser_id = $1 AND account_id = $2 "
                "RETURNING session_id",
                browser_id,
                account_id,
            )
            if session_id is None:
                return None
            await conn.execute(
                "UPDATE agent_local_sessions SET revoked_at = NOW(), revoke_reason = 'signed_out' "
                "WHERE id = $1 AND revoked_at IS NULL",
                session_id,
            )
            remaining = int(
                await conn.fetchval(
                    "SELECT count(*) FROM agent_local_browser_accounts WHERE browser_id = $1",
                    browser_id,
                )
            )
            await conn.execute(
                "UPDATE agent_local_browser_sessions SET "
                "active_account_id = CASE WHEN active_account_id = $2 THEN NULL "
                "ELSE active_account_id END, "
                "revoked_at = CASE WHEN $3 = 0 THEN NOW() ELSE revoked_at END WHERE id = $1",
                browser_id,
                account_id,
                remaining,
            )
            return remaining

    @override
    async def revoke_browser(self, *, browser_id: str) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT 1 FROM agent_local_browser_sessions WHERE id = $1 FOR UPDATE", browser_id
            )
            await conn.execute(
                "UPDATE agent_local_sessions SET revoked_at = NOW(), revoke_reason = 'signed_out' "
                "WHERE revoked_at IS NULL AND id IN (SELECT session_id FROM "
                "agent_local_browser_accounts WHERE browser_id = $1)",
                browser_id,
            )
            await conn.execute(
                "DELETE FROM agent_local_browser_accounts WHERE browser_id = $1", browser_id
            )
            await conn.execute(
                "UPDATE agent_local_browser_sessions SET revoked_at = NOW(), "
                "active_account_id = NULL WHERE id = $1 AND revoked_at IS NULL",
                browser_id,
            )

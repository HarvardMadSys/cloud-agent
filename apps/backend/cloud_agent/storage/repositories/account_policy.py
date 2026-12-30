"""Phone codes, sign-in events, the signup domain allowlist and first-run setup.

One open phone code per (number, purpose, account): reserved inactive before the message is
sent, activated once the provider accepted it, consumed once, and every check counted
against its attempts in the check's own transaction. Numbers and codes are stored only as
keyed hashes.
"""

from __future__ import annotations

import hmac
import math
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.account_records import SignupDomain
from cloud_agent.domain.accounts import PHONE_ACCOUNT_PURPOSES, AccountRecord, IdentifierTaken
from cloud_agent.storage._sql.advisory import LOCK_KEY_SQL
from cloud_agent.storage._sql.local_accounts import (
    count_hit,
    delete_login_events,
    read_account,
    saved_signup_policy,
    write_audit,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    import asyncpg

    from cloud_agent.domain.signup_domains import SignupPolicy


async def _owner_eligible(conn: Any, account_id: str | None, purpose: str) -> bool:
    if account_id is None:
        return True
    status = await conn.fetchval(
        "SELECT status FROM agent_local_accounts WHERE id = $1 FOR UPDATE", account_id
    )
    if status is None or status == "deleted":
        return False
    return purpose not in PHONE_ACCOUNT_PURPOSES or status == "active"


class PolicyMixin:
    """Codes, events, domains and setup; mixed into the local-account repository."""

    _pool: asyncpg.Pool

    async def reserve_phone_code(
        self,
        *,
        phone_hash: bytes,
        purpose: str,
        account_id: str | None,
        challenge_id: str,
        code_hash: bytes,
        expire_s: int,
        cooldown_s: int,
        limits: Sequence[tuple[str, int, int]],
    ) -> int | None:
        """Reserve an inactive code; seconds to wait if the number may not be sent one yet.

        ``limits`` are the number's own ``(bucket, window_s, limit)`` counters. Only a
        request past the cooldown counts, in the reservation's transaction, and it counts
        whether or not the code will be sent, so a limit never tells who has an account.
        One over a limit leaves the open code usable.

        ``None`` refuses the request outright: the account it names is gone,
        deleted or (for an account purpose) not active. Any earlier open code
        for the same (number, purpose, account) is replaced.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if not await _owner_eligible(conn, account_id, purpose):
                return None
            # One number's sends serialize, so two requests cannot both pass the cooldown.
            await conn.execute(
                f"SELECT pg_advisory_xact_lock({LOCK_KEY_SQL})",
                "cloud-agent:phone-code:" + phone_hash.hex(),
            )
            since = await conn.fetchval(
                "SELECT extract(epoch FROM NOW() - max(created_at)) FROM agent_local_phone_codes "
                "WHERE phone_hash = $1",
                phone_hash,
            )
            if since is not None and float(since) < cooldown_s:
                return max(1, int(cooldown_s - float(since)) + 1)
            for bucket, window_s, limit in limits:
                hits, remaining = await count_hit(
                    conn, bucket=bucket, key_hash=phone_hash, window_s=window_s
                )
                if hits > limit:
                    return math.ceil(remaining)
            await conn.execute(
                "DELETE FROM agent_local_phone_codes WHERE expires_at < NOW() - INTERVAL '1 day'"
            )
            await conn.execute(
                """
                INSERT INTO agent_local_phone_codes
                    (phone_hash, purpose, account_key, challenge_id, code_hash, expires_at)
                VALUES ($1, $2, $3, $4, $5, NOW() + make_interval(secs => $6))
                ON CONFLICT (phone_hash, purpose, account_key) DO UPDATE SET
                    challenge_id = EXCLUDED.challenge_id, code_hash = EXCLUDED.code_hash,
                    expires_at = EXCLUDED.expires_at, attempts = 0, active = FALSE,
                    consumed_at = NULL, created_at = NOW()
                """,
                phone_hash,
                purpose,
                account_id or "",
                challenge_id,
                code_hash,
                int(expire_s),
            )
            return 0

    async def activate_phone_code(self, challenge_id: str) -> bool:
        """Activate only the code whose message the provider accepted."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchval(
                "UPDATE agent_local_phone_codes SET active = TRUE WHERE challenge_id = $1 "
                "AND expires_at > NOW() AND consumed_at IS NULL RETURNING 1",
                challenge_id,
            )
        return row is not None

    async def invalidate_phone_code(self, challenge_id: str) -> None:
        """Make a code that was not sent, or not eligible, unusable, without touching a newer one.

        The row stays, inactive and spent, so it still counts toward the
        number's cooldown: a request answers the same whether or not the
        number has an account, as HybridInference's attempts table makes it.
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_phone_codes SET active = FALSE, consumed_at = NOW() "
                "WHERE challenge_id = $1",
                challenge_id,
            )

    async def phone_code_requested(self, phone_hash: bytes) -> bool:
        """Whether a code asked for this number, sent or not, has not expired yet."""
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM agent_local_phone_codes "
                "WHERE phone_hash = $1 AND expires_at > NOW())",
                phone_hash,
            )

    async def consume_phone_code(
        self,
        *,
        phone_hash: bytes,
        purpose: str,
        account_id: str | None,
        code_hash: bytes,
        max_attempts: int,
    ) -> bool:
        """Spend one check of the open code; whether it matched (and is now consumed).

        The attempt counts whether or not it matches, committed with the check.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if not await _owner_eligible(conn, account_id, purpose):
                return False
            row = await conn.fetchrow(
                "SELECT code_hash, active, consumed_at, attempts, expires_at > NOW() AS unexpired "
                "FROM agent_local_phone_codes "
                "WHERE phone_hash = $1 AND purpose = $2 AND account_key = $3 FOR UPDATE",
                phone_hash,
                purpose,
                account_id or "",
            )
            if (
                row is None
                or not row["active"]
                or not row["unexpired"]
                or row["consumed_at"] is not None
                or int(row["attempts"]) >= max_attempts
            ):
                return False
            valid = hmac.compare_digest(bytes(row["code_hash"]), code_hash)
            await conn.execute(
                "UPDATE agent_local_phone_codes SET attempts = attempts + 1, "
                "consumed_at = CASE WHEN $4 THEN NOW() ELSE consumed_at END "
                "WHERE phone_hash = $1 AND purpose = $2 AND account_key = $3",
                phone_hash,
                purpose,
                account_id or "",
                valid,
            )
            return valid

    async def record_account_audit(
        self,
        *,
        action: str,
        actor_id: str,
        admin_ip: str,
        account_id: str | None,
        details: dict[str, Any],
    ) -> None:
        """One audit row for an account event that is not an administrator action."""
        async with self._pool.acquire() as conn:
            await write_audit(
                conn,
                action=action,
                actor_id=actor_id,
                admin_ip=admin_ip,
                account_id=account_id,
                details=details,
            )

    async def admin_emails(self) -> list[str]:
        """The verified emails of every active local administrator."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT i.value FROM agent_local_accounts a "
                "JOIN agent_local_login_identities i ON i.account_id = a.id "
                "AND i.kind = 'email' AND i.verified_at IS NOT NULL "
                "WHERE a.is_admin AND a.status = 'active' ORDER BY a.created_at"
            )
        return [row["value"] for row in rows]

    async def record_login_event(
        self,
        *,
        account_id: str | None,
        method: str,
        identifier: str,
        outcome: str,
        failure_reason: str | None,
        ip: str,
        user_agent: str | None,
    ) -> None:
        """Record one sign-in attempt. The identifier is as normalized, never a password."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO agent_local_login_events
                    (account_id, method, identifier, outcome, failure_reason, ip, user_agent)
                SELECT $1, $2, $3, $4, $5, $6, $7
                WHERE $1::text IS NULL OR EXISTS (SELECT 1 FROM agent_local_accounts WHERE id = $1)
                """,
                account_id,
                method,
                identifier[:320],
                outcome,
                failure_reason,
                ip[:64],
                (user_agent or None) and user_agent[:512],
            )

    async def login_events(self, *, account_id: str, limit: int) -> list[dict[str, Any]]:
        """An account's most recent sign-in events, newest first."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT method, outcome, failure_reason, ip, user_agent, created_at "
                "FROM agent_local_login_events WHERE account_id = $1 "
                "ORDER BY created_at DESC, id DESC LIMIT $2",
                account_id,
                limit,
            )
        return [dict(row) for row in rows]

    async def login_events_before(self, before: datetime) -> tuple[int, datetime | None]:
        """How many sign-in events are older than ``before``, and when the oldest of all was."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT (SELECT COUNT(*) FROM agent_local_login_events WHERE created_at < $1) "
                "AS older, (SELECT MIN(created_at) FROM agent_local_login_events) AS oldest",
                before,
            )
        return row["older"], row["oldest"]

    async def purge_login_events_before(
        self, before: datetime, *, actor_id: str, admin_ip: str
    ) -> int:
        """Delete everyone's sign-in events older than ``before``; how many were deleted."""
        async with self._pool.acquire() as conn, conn.transaction():
            status = await conn.execute(
                "DELETE FROM agent_local_login_events WHERE created_at < $1", before
            )
            deleted = int(status.split()[-1])
            await write_audit(
                conn,
                action="agent.local_login_events.purge",
                actor_id=actor_id,
                admin_ip=admin_ip,
                account_id=None,
                details={"before": before.isoformat(), "deleted": deleted},
            )
        return deleted

    async def purge_login_events(self, *, account_id: str) -> int:
        """Delete the sign-in events of one account; how many were deleted.

        Also those recorded under one of its identifiers alone.
        """
        async with self._pool.acquire() as conn:
            return await delete_login_events(conn, account_id)

    async def read_signup_policy(self) -> SignupPolicy:
        """Whom the saved settings approve without an administrator, as they are now."""
        async with self._pool.acquire() as conn:
            return await saved_signup_policy(conn)

    async def list_signup_domains(self) -> list[SignupDomain]:
        """The entries of the domain setting, by domain, each with when it was added."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT domain, is_wildcard, created_at, created_by FROM agent_local_signup_domains "
                "ORDER BY domain, is_wildcard"
            )
        return [SignupDomain(**dict(row)) for row in rows]

    async def setup_code(self, candidate: str) -> str | None:
        """The pending setup code, created from ``candidate`` on first sight; ``None`` once done.

        Setup creates the first administrator. A database that already has
        one is set up: the marker is written on sight, so an upgrade, or an
        administrator the operator made with the command line, never shows
        the setup page. Unlike HybridInference, sign-up is not refused while
        setup is pending: a signed-up account is never an administrator here,
        so it cannot take the deployment, and it does not close setup either.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                f"SELECT pg_advisory_xact_lock({LOCK_KEY_SQL})", "cloud-agent:local-setup"
            )
            row = await conn.fetchrow(
                "SELECT setup_code, completed_at FROM agent_local_setup WHERE singleton"
            )
            has_admin = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM agent_local_accounts WHERE is_admin)"
            )
            if row is not None and (row["setup_code"] is None or not has_admin):
                return row["setup_code"]
            if has_admin:
                # An administrator made some other way closes setup as well.
                await conn.execute(
                    "INSERT INTO agent_local_setup (completed_at) VALUES (NOW()) "
                    "ON CONFLICT (singleton) DO UPDATE SET setup_code = NULL, completed_at = NOW()"
                )
                return None
            await conn.execute("INSERT INTO agent_local_setup (setup_code) VALUES ($1)", candidate)
            return candidate

    async def setup_pending(self) -> bool:
        """Whether first-run setup is still open, without writing anything."""
        async with self._pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT NOT EXISTS (SELECT 1 FROM agent_local_accounts WHERE is_admin) "
                    "AND NOT EXISTS (SELECT 1 FROM agent_local_setup WHERE completed_at IS NOT NULL)"
                )
            )

    async def complete_setup(
        self,
        *,
        account_id: str,
        login_name: str,
        password_hash: str,
        user_name: str | None,
        admin_ip: str,
    ) -> AccountRecord | None:
        """Create the first administrator and close setup, atomically; ``None`` if already done.

        Raises:
            IdentifierTaken: The login name already signs in to an account.

        The account signs in by login name and is verified, approved and an
        administrator. Of two concurrent requests with the right code exactly
        one succeeds: both take the setup lock and re-check it is pending.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                f"SELECT pg_advisory_xact_lock({LOCK_KEY_SQL})", "cloud-agent:local-setup"
            )
            pending = await conn.fetchval(
                "SELECT setup_code IS NOT NULL FROM agent_local_setup WHERE singleton"
            )
            if not pending or await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM agent_local_accounts WHERE is_admin)"
            ):
                return None
            if await conn.fetchval(
                "SELECT 1 FROM agent_local_login_identities "
                "WHERE kind = 'login_name' AND value_normalized = $1",
                login_name,
            ):
                raise IdentifierTaken
            await conn.execute(
                "INSERT INTO agent_local_accounts (id, user_name, is_admin) VALUES ($1, $2, TRUE)",
                account_id,
                user_name,
            )
            await conn.execute(
                "INSERT INTO agent_local_login_identities "
                "(account_id, kind, value, value_normalized, verified_at, verified_by) "
                "VALUES ($1, 'login_name', $2, $2, NOW(), 'operator')",
                account_id,
                login_name,
            )
            await conn.execute(
                "INSERT INTO agent_local_password_credentials (account_id, password_hash) "
                "VALUES ($1, $2)",
                account_id,
                password_hash,
            )
            await conn.execute(
                "INSERT INTO agent_local_admissions (account_id, status, reviewed_at, reviewed_by) "
                "VALUES ($1, 'approved', NOW(), 'first-run-setup')",
                account_id,
            )
            await conn.execute(
                "UPDATE agent_local_setup SET setup_code = NULL, completed_at = NOW() "
                "WHERE singleton"
            )
            await write_audit(
                conn,
                action="agent.local_account.setup_admin",
                actor_id="first-run-setup",
                admin_ip=admin_ip,
                account_id=account_id,
                details={"to": {"status": "active", "admission": "approved", "is_admin": True}},
            )
            return await read_account(conn, account_id)

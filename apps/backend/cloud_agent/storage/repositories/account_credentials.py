"""Emailed tokens, passwords and bound identifiers of local accounts.

Every change locks the account row first (:mod:`cloud_agent.storage._sql.local_accounts`)
and bumps the account's version, so an administrator's action read before it is refused.
"""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING, Any, Literal, override

import asyncpg

from cloud_agent.domain.accounts import (
    AccountRecord,
    IdentifierTaken,
    ProviderLinkTaken,
    accepted_at_review,
    keeps_a_way_in,
    keeps_provider_link,
)
from cloud_agent.ports.accounts import EmailBinding, LocalAccountRepository, PasswordReset
from cloud_agent.storage._sql.local_accounts import (
    BUMP_VERSION_SQL,
    PROVE_PROVIDER_SQL,
    REVOKE_OTHER_SESSIONS_SQL,
    REVOKE_SESSIONS_SQL,
    NotBindable,
    lock_account_row,
    locked_account,
    write_audit,
)
from cloud_agent.storage._sql.local_erasure import has_work
from cloud_agent.storage._sql.model_connections import DELETE_CONNECTION_SQL
from cloud_agent.storage._sql.subscription_logins import forget_every_login

if TYPE_CHECKING:
    from cloud_agent.ports.accounts import EmailCodeCheck, EmailTokenPurpose

_CONSUME_ALL_OF_SQL = """
UPDATE agent_local_auth_tokens SET consumed_at = NOW()
WHERE account_id = $1 AND purpose = $2 AND consumed_at IS NULL
"""

# A link or the code its mail shows proves the mailbox, also of an address accepted
# unproven while verification was off.
_PROVE_EMAIL_SQL = """
UPDATE agent_local_login_identities
SET verified_at = coalesce(verified_at, NOW()), verified_by = 'link'
WHERE account_id = $1 AND kind = 'email' AND (verified_at IS NULL OR verified_by = 'policy')
RETURNING 1
"""


async def _prove_email(conn: Any, account_id: str) -> None:
    if await conn.fetchval(_PROVE_EMAIL_SQL, account_id):
        await conn.execute(BUMP_VERSION_SQL, account_id)


async def _upsert_password(conn: Any, account_id: str, password_hash: str) -> None:
    await conn.execute(
        """
        INSERT INTO agent_local_password_credentials (account_id, password_hash)
        VALUES ($1, $2)
        ON CONFLICT (account_id) DO UPDATE
        SET password_hash = EXCLUDED.password_hash, password_changed_at = NOW()
        """,
        account_id,
        password_hash,
    )


async def _clear_claimants_details(conn: Any, account_id: str) -> None:
    """Drop what whoever claimed an unproven address wrote, as its holder takes it back.

    The phone and the provider link would sign the claimant in again after the reset, to an
    address the reset has just proven and the admin and signup-domain lists trust. The kept
    vendor sign-ins would run the holder's chats on the claimant's vendor accounts, and so would
    the account a model setup made for the claimant, who can open it at the provider.
    """
    await conn.execute(
        "UPDATE agent_local_accounts SET user_name = NULL, tos_accepted_at = NULL, "
        "locale = NULL, locale_chosen_at = NULL WHERE id = $1",
        account_id,
    )
    removed = await conn.fetch(
        "DELETE FROM agent_local_login_identities "
        "WHERE account_id = $1 AND kind IN ('phone', 'provider') RETURNING kind",
        account_id,
    )
    forgotten = await forget_every_login(conn, account_id)
    setup = await conn.fetchrow(
        "DELETE FROM agent_model_account_handles WHERE user_id = $1 RETURNING connection_id",
        account_id,
    )
    if setup is not None and setup["connection_id"] is not None:
        await conn.execute(DELETE_CONNECTION_SQL, setup["connection_id"], account_id)
    previous = await conn.fetchval(
        "UPDATE agent_local_admissions a SET purpose = '', "
        "status = CASE WHEN a.status = 'pending' THEN 'not_applied' ELSE a.status END, "
        "submitted_at = CASE WHEN a.status = 'pending' THEN NULL ELSE a.submitted_at END "
        "FROM agent_local_admissions old WHERE a.account_id = $1 AND old.account_id = $1 "
        "RETURNING old.status",
        account_id,
    )
    await write_audit(
        conn,
        action="agent.local_account.reclaim",
        actor_id="password-reset",
        admin_ip="local",
        account_id=account_id,
        details={
            "admission_before": previous,
            "identities_removed": sorted(row["kind"] for row in removed),
            "kept_sign_ins_forgotten": forgotten,
            "model_account_forgotten": setup is not None,
        },
    )


_PROVIDER_HOLDER_SQL = """
SELECT account_id FROM agent_local_login_identities
WHERE kind = 'provider' AND value_normalized = $1
"""


#: Whether the owner closed the account. The two times are those of one transaction, so a closing
#: by an administrator, before or after, does not match.
_SELF_CLOSED_SQL = """
SELECT EXISTS (
    SELECT 1 FROM agent_admin_audit_log l
    JOIN agent_local_accounts a ON a.id = l.target_user_id AND a.deleted_at = l.created_at
    WHERE l.target_user_id = $1 AND l.action = 'agent.local_account.self_delete'
)
"""


async def _release_provider(
    conn: Any, holder: AccountRecord, identity_key: str, *, to: str
) -> None:
    """Remove the link from ``holder``, whose row is locked, for the account ``to``.

    Does nothing when the holder lost the link before its row was locked.
    """
    if holder.provider_key != identity_key:
        return
    kept = keeps_provider_link(
        holder,
        self_closed=await conn.fetchval(_SELF_CLOSED_SQL, holder.id),
        has_work=await has_work(conn, holder.id),
    )
    if kept is not None:
        raise ProviderLinkTaken(kept)
    await conn.execute(
        "DELETE FROM agent_local_login_identities "
        "WHERE account_id = $1 AND kind = 'provider' AND value_normalized = $2",
        holder.id,
        identity_key,
    )
    await conn.execute(BUMP_VERSION_SQL, holder.id)
    await write_audit(
        conn,
        action="agent.local_account.unlink_provider",
        actor_id=f"self:{to}",
        admin_ip="local",
        account_id=holder.id,
        details={"moved_to": to},
    )


class CredentialsMixin(LocalAccountRepository):
    """Tokens, passwords and identifiers; mixed into the local-account repository."""

    _pool: asyncpg.Pool

    async def _approve_by_policy(
        self, conn: Any, account_id: str, *, from_provider: bool = False
    ) -> None:
        """Approve the account, if it is verified now and the settings saved approve it.

        Without an administrator, and audited. For the transaction that verifies the account: when
        the settings cannot be read this raises, which undoes the verification, so that its link
        works once more and nobody is approved by a guess. ``from_provider`` is a new account of the
        sign-in provider, which its own setting may approve too.
        """
        raise NotImplementedError

    @override
    async def issue_email_token(
        self,
        *,
        account_id: str,
        purpose: EmailTokenPurpose,
        token_hash: bytes,
        ttl_s: float,
        pending_email: str | None = None,
        pending_email_normalized: str | None = None,
        code_hash: bytes | None = None,
    ) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            # Orders concurrent issues: the second consumes the first's token.
            await lock_account_row(conn, account_id)
            await conn.execute(_CONSUME_ALL_OF_SQL, account_id, purpose)
            await conn.execute(
                """
                INSERT INTO agent_local_auth_tokens
                    (token_hash, account_id, purpose, expires_at, pending_email,
                     pending_email_normalized, code_hash)
                VALUES ($1, $2, $3, NOW() + make_interval(secs => $4), $5, $6, $7)
                """,
                token_hash,
                account_id,
                purpose,
                float(ttl_s),
                pending_email,
                pending_email_normalized,
                code_hash,
            )
            # A bounded sweep of abandoned sign-ups' tokens.
            await conn.execute(
                "DELETE FROM agent_local_auth_tokens WHERE token_hash IN ("
                "SELECT token_hash FROM agent_local_auth_tokens "
                "WHERE expires_at < NOW() - INTERVAL '1 day' LIMIT 100)"
            )

    @override
    async def consume_email_tokens(self, *, account_id: str, purpose: EmailTokenPurpose) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_account_row(conn, account_id)
            await conn.execute(_CONSUME_ALL_OF_SQL, account_id, purpose)

    async def _consume_token(
        self, conn: Any, token_hash: bytes, purpose: EmailTokenPurpose
    ) -> str | None:
        # The account row before the token's, the order every other writer takes.
        account_id = await conn.fetchval(
            "SELECT account_id FROM agent_local_auth_tokens WHERE token_hash = $1 AND purpose = $2",
            token_hash,
            purpose,
        )
        if account_id is None:
            return None
        await lock_account_row(conn, account_id)
        # One UPDATE decides single use between concurrent redemptions.
        return await conn.fetchval(
            """
            UPDATE agent_local_auth_tokens SET consumed_at = NOW()
            WHERE token_hash = $1 AND purpose = $2 AND consumed_at IS NULL
              AND expires_at > NOW()
            RETURNING account_id
            """,
            token_hash,
            purpose,
        )

    @override
    async def open_email_token(self, *, token_hash: bytes) -> tuple[EmailTokenPurpose, str] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT purpose, account_id FROM agent_local_auth_tokens WHERE token_hash = $1 "
                "AND consumed_at IS NULL AND expires_at > NOW()",
                token_hash,
            )
        return None if row is None else (row["purpose"], str(row["account_id"]))

    @override
    async def verify_email(self, *, token_hash: bytes) -> str | None:
        async with self._pool.acquire() as conn, conn.transaction():
            consumed = await self._consume_token(conn, token_hash, "verify_email")
            if consumed is None:
                return None
            account_id = str(consumed)
            await _prove_email(conn, account_id)
            await self._approve_by_policy(conn, account_id)
            return account_id

    @override
    async def verify_email_code(
        self, *, account_id: str, code_hash: bytes, max_attempts: int, max_failures: int
    ) -> EmailCodeCheck:
        async with self._pool.acquire() as conn, conn.transaction():
            # The account row first; locking it reads the count as its last writer left it.
            failures = await conn.fetchval(
                "SELECT email_code_failures FROM agent_local_accounts WHERE id = $1 FOR UPDATE",
                account_id,
            )
            if failures is None:
                return "unmatched"
            if int(failures) >= max_failures:
                return "exhausted"
            row = await conn.fetchrow(
                "SELECT token_hash, code_hash, code_attempts FROM agent_local_auth_tokens "
                "WHERE account_id = $1 AND purpose = 'verify_email' AND consumed_at IS NULL "
                "AND expires_at > NOW() AND code_hash IS NOT NULL "
                "ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
                account_id,
            )
            if row is None or int(row["code_attempts"]) >= max_attempts:
                return "unmatched"
            matched = hmac.compare_digest(bytes(row["code_hash"]), code_hash)
            await conn.execute(
                "UPDATE agent_local_auth_tokens SET code_attempts = code_attempts + 1, "
                "consumed_at = CASE WHEN $2 THEN NOW() ELSE consumed_at END "
                "WHERE token_hash = $1",
                row["token_hash"],
                matched,
            )
            if not matched:
                await conn.execute(
                    "UPDATE agent_local_accounts SET email_code_failures = email_code_failures + 1 "
                    "WHERE id = $1",
                    account_id,
                )
                return "unmatched"
            await _prove_email(conn, account_id)
            await self._approve_by_policy(conn, account_id)
            return "matched"

    @override
    async def bind_email(self, *, token_hash: bytes) -> EmailBinding | None:
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                consumed = await self._consume_token(conn, token_hash, "bind_email")
                if consumed is None:
                    return None
                account_id = str(consumed)
                row = await conn.fetchrow(
                    "SELECT pending_email, pending_email_normalized FROM agent_local_auth_tokens "
                    "WHERE token_hash = $1",
                    token_hash,
                )
                current = await locked_account(conn, account_id)
                if current.status != "active":
                    # Rolls the consumption back: the link works once the account is restored.
                    raise NotBindable
                previous = current.email
                await conn.execute(
                    """
                    INSERT INTO agent_local_login_identities
                        (account_id, kind, value, value_normalized, verified_at, verified_by)
                    VALUES ($1, 'email', $2, $3, NOW(), 'link')
                    ON CONFLICT (account_id, kind) DO UPDATE
                    SET value = EXCLUDED.value, value_normalized = EXCLUDED.value_normalized,
                        verified_at = NOW(), verified_by = 'link'
                    """,
                    account_id,
                    row["pending_email"],
                    row["pending_email_normalized"],
                )
                await conn.execute(_CONSUME_ALL_OF_SQL, account_id, "reset_password")
                await conn.execute(_CONSUME_ALL_OF_SQL, account_id, "verify_email")
                await conn.execute(BUMP_VERSION_SQL, account_id)
                await self._approve_by_policy(conn, account_id)
                return EmailBinding(
                    account_id=account_id, previous_email=previous, email=row["pending_email"]
                )
        except asyncpg.UniqueViolationError:
            raise IdentifierTaken from None
        except NotBindable:
            return None

    @override
    async def reset_password(
        self, *, token_hash: bytes, password_hash: str
    ) -> PasswordReset | None:
        async with self._pool.acquire() as conn, conn.transaction():
            consumed = await self._consume_token(conn, token_hash, "reset_password")
            if consumed is None:
                return None
            account_id = str(consumed)
            await _upsert_password(conn, account_id, password_hash)
            was_verified = await conn.fetchval(
                "SELECT identity_verified FROM agent_local_account_access WHERE account_id = $1",
                account_id,
            )
            reclaimed = (
                await conn.fetchval(
                    "SELECT verified_by FROM agent_local_login_identities "
                    "WHERE account_id = $1 AND kind = 'email' FOR UPDATE",
                    account_id,
                )
                == "policy"
            )
            if reclaimed:
                await _clear_claimants_details(conn, account_id)
            await conn.execute(
                "UPDATE agent_local_login_identities "
                "SET verified_at = coalesce(verified_at, NOW()), verified_by = 'link' "
                "WHERE account_id = $1 AND kind = 'email'",
                account_id,
            )
            await conn.execute(
                "UPDATE agent_local_auth_tokens SET consumed_at = NOW() "
                "WHERE account_id = $1 AND consumed_at IS NULL",
                account_id,
            )
            await conn.execute(REVOKE_SESSIONS_SQL, account_id, "password_reset")
            await conn.execute(BUMP_VERSION_SQL, account_id)
            await self._approve_by_policy(conn, account_id)
            return PasswordReset(
                account_id=account_id, verified_identity=not was_verified, reclaimed=reclaimed
            )

    @override
    async def rehash_password(self, *, account_id: str, old_hash: str, new_hash: str) -> bool:
        async with self._pool.acquire() as conn:
            changed = await conn.fetchval(
                "UPDATE agent_local_password_credentials SET password_hash = $3 "
                "WHERE account_id = $1 AND password_hash = $2 RETURNING 1",
                account_id,
                old_hash,
                new_hash,
            )
        return bool(changed)

    @override
    async def stored_password_hash(self, account_id: str) -> str | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT password_hash FROM agent_local_password_credentials WHERE account_id = $1",
                account_id,
            )

    @override
    async def change_password(
        self,
        *,
        account_id: str,
        expected_hash: str | None,
        new_hash: str,
        keep_session_id: str | None,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            current = await locked_account(conn, account_id)
            if current.status != "active":
                return False
            stored = await conn.fetchval(
                "SELECT password_hash FROM agent_local_password_credentials WHERE account_id = $1",
                account_id,
            )
            if stored != expected_hash:
                return False
            await _upsert_password(conn, account_id, new_hash)
            await conn.execute(
                REVOKE_OTHER_SESSIONS_SQL, account_id, "password_changed", keep_session_id
            )
            await conn.execute(_CONSUME_ALL_OF_SQL, account_id, "reset_password")
            await conn.execute(_CONSUME_ALL_OF_SQL, account_id, "bind_email")
            await conn.execute(BUMP_VERSION_SQL, account_id)
            return True

    @override
    async def bind_phone(self, *, account_id: str, phone: str) -> bool:
        return await self._bind_once(account_id, "phone", phone, phone, verified_by="code")

    @override
    async def link_provider(
        self, *, account_id: str, subject: str, identity_key: str, proven: bool = True
    ) -> bool:
        linked = await self._bind_once(
            account_id, "provider", subject, identity_key, verified_by="provider", proven=proven
        )
        if linked and proven:
            async with self._pool.acquire() as conn:
                await conn.execute(PROVE_PROVIDER_SQL, account_id, identity_key)
        return linked

    async def _bind_once(
        self,
        account_id: str,
        kind: Literal["phone", "provider"],
        value: str,
        normalized: str,
        *,
        verified_by: str,
        proven: bool = True,
    ) -> bool:
        """Bind an identity the account lacks; whether it now holds exactly this one.

        A provider link comes over from an account its owner closed, where
        :func:`keeps_provider_link` allows it. The table's unique key decides between two
        accounts binding the same identity at once.
        """
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                holder_id = None
                if kind == "provider":
                    holder_id = await conn.fetchval(_PROVIDER_HOLDER_SQL, normalized)
                locked = {
                    locked_id: await locked_account(conn, locked_id)
                    for locked_id in sorted({account_id, holder_id or account_id})
                }
                current = locked[account_id]
                if current.status != "active":
                    return False
                held = current.phone if kind == "phone" else current.provider_key
                if held is not None:
                    return held == normalized
                if holder_id is not None:
                    await _release_provider(conn, locked[holder_id], normalized, to=account_id)
                await conn.execute(
                    "INSERT INTO agent_local_login_identities "
                    "(account_id, kind, value, value_normalized, verified_at, verified_by, "
                    "owner_proven) VALUES ($1, $2, $3, $4, NOW(), $5, $6)",
                    account_id,
                    kind,
                    value,
                    normalized,
                    verified_by,
                    proven,
                )
                await conn.execute(BUMP_VERSION_SQL, account_id)
                return True
        except asyncpg.UniqueViolationError:
            raise IdentifierTaken from None

    @override
    async def unlink_provider(self, *, account_id: str, keep_session_id: str | None) -> str:
        return (
            await self._remove_identity(
                account_id, "provider", keep_session_id, revoke_reason="provider_unlinked"
            )
            or "unlinked"
        )

    @override
    async def remove_phone(self, *, account_id: str, keep_session_id: str | None) -> str:
        return (
            await self._remove_identity(
                account_id, "phone", keep_session_id, revoke_reason="phone_removed"
            )
            or "removed"
        )

    async def _remove_identity(
        self,
        account_id: str,
        kind: Literal["phone", "provider"],
        keep_session_id: str | None,
        *,
        revoke_reason: str,
    ) -> str | None:
        """Remove an identity and end the other sessions; why not, if refused."""
        async with self._pool.acquire() as conn, conn.transaction():
            current = await locked_account(conn, account_id)
            if current.status != "active":
                return "unavailable"
            if (current.phone if kind == "phone" else current.provider_key) is None:
                return "not_bound" if kind == "phone" else "not_linked"
            if not accepted_at_review(current):
                return "not_accepted"
            if not keeps_a_way_in(current, without=kind):
                return "last_method"
            await conn.execute(
                "DELETE FROM agent_local_login_identities WHERE account_id = $1 AND kind = $2",
                account_id,
                kind,
            )
            await conn.execute(
                REVOKE_OTHER_SESSIONS_SQL, account_id, revoke_reason, keep_session_id
            )
            await conn.execute(BUMP_VERSION_SQL, account_id)
            return None

    @override
    async def identifier_owner(self, kind: str, normalized: str) -> str | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT account_id FROM agent_local_login_identities "
                "WHERE kind = $1 AND value_normalized = $2",
                kind,
                normalized,
            )

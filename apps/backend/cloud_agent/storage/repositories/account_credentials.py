"""Emailed tokens, passwords and bound identifiers of local accounts.

Every change locks the account row first (:mod:`cloud_agent.storage._sql.local_accounts`)
and bumps the account's version, so an administrator's action read before it is refused.
"""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING, Any, Literal

import asyncpg

from cloud_agent.domain.account_records import EmailBinding, PasswordReset
from cloud_agent.domain.accounts import (
    AccountRecord,
    IdentifierTaken,
    ProviderLinkTaken,
    accepted_at_review,
    keeps_a_way_in,
    keeps_provider_link,
)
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
    from cloud_agent.domain.account_records import EmailCodeCheck, EmailTokenPurpose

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


class CredentialsMixin:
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
        """Store a new token, consuming every earlier open one of the same purpose.

        A ``bind_email`` token carries the address it will bind, which is what
        a link sent to that address proves. A ``verify_email`` token may carry
        ``code_hash``, the hash of the code its mail shows
        (:meth:`verify_email_code`).
        """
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

    async def consume_email_tokens(self, *, account_id: str, purpose: EmailTokenPurpose) -> None:
        """Consume every open token of one purpose: no link already sent for it works any more."""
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

    async def open_email_token(self, *, token_hash: bytes) -> tuple[EmailTokenPurpose, str] | None:
        """The purpose and account of an open token, or ``None``; nothing is consumed.

        Read before a link is redeemed, to ask who redeems it first; the
        redemption still decides single use.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT purpose, account_id FROM agent_local_auth_tokens WHERE token_hash = $1 "
                "AND consumed_at IS NULL AND expires_at > NOW()",
                token_hash,
            )
        return None if row is None else (row["purpose"], str(row["account_id"]))

    async def verify_email(self, *, token_hash: bytes) -> str | None:
        """Consume a verification token and mark its email verified; its account id."""
        async with self._pool.acquire() as conn, conn.transaction():
            consumed = await self._consume_token(conn, token_hash, "verify_email")
            if consumed is None:
                return None
            account_id = str(consumed)
            await _prove_email(conn, account_id)
            await self._approve_by_policy(conn, account_id)
            return account_id

    async def verify_email_code(
        self, *, account_id: str, code_hash: bytes, max_attempts: int, max_failures: int
    ) -> EmailCodeCheck:
        """Spend one check of the code of the account's open verification link; what it came to.

        A match consumes the link, and so its code, and marks the email
        verified, as following the link does. Every check counts, right or
        wrong, committed with it, and a code checked ``max_attempts`` times
        matches nothing more: its link still works. Only the link mailed last
        is open, so only its code can match.

        A wrong code also counts against the account, on its own row, where it
        outlasts the link and the sweep of expired links. Once the account has
        entered ``max_failures`` wrong codes, ``exhausted`` answers every check
        and no code is compared: a resend and a new day give no more guesses,
        and only a link proves the address.
        """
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

    async def bind_email(self, *, token_hash: bytes) -> EmailBinding | None:
        """Make a proven address the account's email; ``None`` for an unusable link.

        The address the token carries replaces the current email, verified,
        or becomes the account's first one. Reset links sent to the old
        address are consumed with it: the notice tells that address so.

        Raises:
            IdentifierTaken: Another account signs in with the address now.
                Nothing is consumed: the link stays usable once it is free.
        """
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

    async def reset_password(
        self, *, token_hash: bytes, password_hash: str
    ) -> PasswordReset | None:
        """Consume a reset token, set the password and end every session.

        The link proves control of the mailbox, so it verifies the email too;
        :attr:`PasswordReset.verified_identity` says whether that made the
        identity verified only now.

        An email accepted unproven while verification was off may have been
        claimed by someone other than its holder. The reset is the holder
        taking the account back (:attr:`PasswordReset.reclaimed`): what the
        claimant wrote goes with the claimant's password and sessions (the
        display name, language, Terms acceptance and application text), as do
        the phone number and the sign-in provider link, which would otherwise
        still sign the claimant in, and the vendor sign-ins kept for the
        account's chats, which would sign the holder's chats in to the
        claimant's vendor accounts. A pending application returns to not
        applied for the holder to make, and the reclaim is audited with the
        kinds of identity it removed and the agents whose kept sign-in it
        forgot. Decisions an administrator already made stay, as does the
        sign-in history, which records the claimant. A reset of an address
        already proven takes nothing: its phone, link and kept sign-ins are
        the holder's own.
        """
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

    async def rehash_password(self, *, account_id: str, old_hash: str, new_hash: str) -> bool:
        """Replace a hash made with older parameters, if it is still the stored one.

        Returns whether this call replaced it. ``False`` means another sign-in
        (or a password change) already did; the caller re-reads the stored hash.
        """
        async with self._pool.acquire() as conn:
            changed = await conn.fetchval(
                "UPDATE agent_local_password_credentials SET password_hash = $3 "
                "WHERE account_id = $1 AND password_hash = $2 RETURNING 1",
                account_id,
                old_hash,
                new_hash,
            )
        return bool(changed)

    async def stored_password_hash(self, account_id: str) -> str | None:
        """The account's current password hash, or ``None`` if it has no password."""
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT password_hash FROM agent_local_password_credentials WHERE account_id = $1",
                account_id,
            )

    async def change_password(
        self,
        *,
        account_id: str,
        expected_hash: str | None,
        new_hash: str,
        keep_session_id: str | None,
    ) -> bool:
        """Set a new password if the stored one is still the one the owner proved.

        ``expected_hash`` is the hash the current password was verified
        against, or ``None`` when the account had no password (a phone account
        confirming with a code). Every other session ends, as with a reset;
        ``keep_session_id`` stays signed in. Open reset links are consumed,
        and so are links to change the email, which whoever held the old
        password could have requested to an address of their own: each would
        be another way back in. ``False`` when the password changed meanwhile,
        or the account is no longer active.
        """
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

    async def bind_phone(self, *, account_id: str, phone: str) -> bool:
        """Bind a phone number proven by a code, to an active account without one.

        As HybridInference, binding never replaces or merges: an account that
        already has a different number keeps it (``False``), and so does one
        that is not active. The caller confirmed the owner: a number is
        another way into the account.

        Raises:
            IdentifierTaken: Another account signs in with the number.
        """
        return await self._bind_once(account_id, "phone", phone, phone, verified_by="code")

    async def link_provider(
        self, *, account_id: str, subject: str, identity_key: str, proven: bool = True
    ) -> bool:
        """Link an identity provider account its token proved to an active account without one.

        As a phone binding, linking never replaces or merges: an account linked
        to another provider account keeps it (``False``), and so does one that
        is not active. An account the same person closed gives its link up
        where ``domain.accounts.keeps_provider_link`` allows it.

        Raises:
            ProviderLinkTaken: Another account is linked to the provider
                account and keeps it.
            IdentifierTaken: Another account was linked to it meanwhile.
        """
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

    async def unlink_provider(self, *, account_id: str, keep_session_id: str | None) -> str:
        """Remove the account's identity provider link; what happened, as one word.

        ``unlinked``; ``not_linked`` when it has none; ``not_accepted`` when
        its last review turned it down or withdrew it, so that its owner
        cannot start over with the link; ``last_method`` when it would be left with no other way to sign in (a phone, or a password with
        a login name or a verified email); ``unavailable`` when it is not
        active. Every other session ends, as with a password change: a session
        the provider opened cannot be told from the rest, and unlinking is
        what an owner does when that account is no longer theirs alone.
        ``keep_session_id`` stays signed in. The caller confirmed the owner.
        """
        return (
            await self._remove_identity(
                account_id, "provider", keep_session_id, revoke_reason="provider_unlinked"
            )
            or "unlinked"
        )

    async def remove_phone(self, *, account_id: str, keep_session_id: str | None) -> str:
        """Remove the account's phone number; what happened, as one word.

        ``removed``; ``not_bound`` when it has none; ``not_accepted`` as for
        unlinking; ``last_method`` when it would be left with no other way to sign in (the provider link, or a
        password with a login name or a verified email); ``unavailable`` when
        it is not active. Every other session ends, as when the provider is
        unlinked: a session the number's codes opened cannot be told from the
        rest, and an owner removes a number that may no longer be theirs
        alone. ``keep_session_id`` stays signed in. The caller confirmed the
        owner.
        """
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

    async def identifier_owner(self, kind: str, normalized: str) -> str | None:
        """The account an identifier belongs to, or ``None``."""
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT account_id FROM agent_local_login_identities "
                "WHERE kind = $1 AND value_normalized = $2",
                kind,
                normalized,
            )

"""Postgres implementation of the named admin tokens port.

A token is stored by the keyed hash of its secret, never the secret, with the
fingerprint of the key that hash was made with. Creating and revoking one
write their audit rows in the same transaction as the change, through
:func:`cloud_agent.storage._sql.admin_audit.insert_audit_row`, so the change
and its record commit together. These are security actions: unlike most
writers, they fail when their row cannot be written
(:class:`~cloud_agent.ports.admin_tokens.AdminTokenAuditFailed`), and the
change rolls back. A use of the shared ``ADMIN_TOKEN`` is recorded at most
once per client per window: the check and the write hold a
transaction-scoped advisory lock on that client.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.admin_tokens import SHARED_ADMIN_TOKEN_ACTOR
from cloud_agent.ports.admin_tokens import AdminTokenAuditFailed, AdminTokenNameTaken
from cloud_agent.storage._sql.admin_audit import insert_audit_row

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.ports.admin_tokens import SharedUseRecord

#: Every column a reader is given, with the owner's name as the Audit log gives
#: one (``storage._sql.admin_audit.NAMES_SQL``) and the database's clock.
_SELECT = """
SELECT t.id, t.name, t.purpose, t.scope, t.owner_account_id, t.key_fingerprint,
       t.created_at, t.created_by, t.expires_at, t.revoked_at, t.revoked_by,
       t.last_used_at, t.last_used_ip,
       COALESCE(n.value, e.value, p.value, a.user_name) AS owner_label,
       a.status = 'deleted' AS owner_deleted,
       now() AS now
FROM agent_admin_tokens t
JOIN agent_local_accounts a ON a.id = t.owner_account_id
LEFT JOIN agent_local_login_identities n ON n.account_id = a.id AND n.kind = 'login_name'
LEFT JOIN agent_local_login_identities e ON e.account_id = a.id AND e.kind = 'email'
LEFT JOIN agent_local_login_identities p ON p.account_id = a.id AND p.kind = 'phone'
"""

#: The most tokens the list answers; a deployment has a handful.
LIST_LIMIT = 500

_INSERT_SQL = """
INSERT INTO agent_admin_tokens
    (id, name, purpose, scope, owner_account_id, token_hash, key_fingerprint, created_by,
     expires_at)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, now() + make_interval(days => $9))
"""

_REVOKE_SQL = """
UPDATE agent_admin_tokens SET revoked_at = now(), revoked_by = $2
WHERE id = $1 AND revoked_at IS NULL
RETURNING id
"""

_BY_HASH_SQL = """
SELECT id, name, scope, owner_account_id, expires_at, revoked_at,
       last_used_at, last_used_ip, now() AS now
FROM agent_admin_tokens WHERE token_hash = $1
"""

_USE_SQL = """
UPDATE agent_admin_tokens SET last_used_at = now(), last_used_ip = $2
WHERE id = $1
  AND (last_used_at IS NULL OR last_used_at < $3 OR last_used_ip IS DISTINCT FROM $2)
"""

#: A row for the same client inside the window already records the use: the
#: same address and, where the address is no one client's own, the same
#: User-Agent hash.
_RECENT_SHARED_USE_SQL = """
SELECT EXISTS (
    SELECT 1 FROM agent_admin_audit_log
    WHERE created_at > now() - make_interval(secs => $2)
      AND action = 'agent.admin_token.shared_use' AND actor_id = $1 AND admin_ip = $3
      AND details->>'user_agent_hash' IS NOT DISTINCT FROM $4::text
)
"""

#: The lock one client's check and write hold, so two control planes never
#: both write its row.
_SHARED_USE_LOCK_SQL = """
SELECT pg_advisory_xact_lock(
    hashtextextended('admin-token-use:' || $1::text || ' ' || coalesce($2::text, ''), 0)
)
"""


class PostgresAdminTokenRepository:
    """Named admin tokens, and the record of the shared token's uses."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def create_token(
        self,
        *,
        token_id: str,
        name: str,
        purpose: str,
        scope: str,
        owner_account_id: str,
        token_hash: bytes,
        key_fingerprint: bytes,
        expires_in_days: int,
        actor_id: str,
        admin_ip: str,
    ) -> dict[str, Any]:
        """Store a new token and its audit row together (see the port)."""
        async with self._pool.acquire() as conn, conn.transaction():
            try:
                await conn.execute(
                    _INSERT_SQL,
                    token_id,
                    name,
                    purpose,
                    scope,
                    owner_account_id,
                    token_hash,
                    key_fingerprint,
                    actor_id,
                    expires_in_days,
                )
            except asyncpg.UniqueViolationError as exc:
                if exc.constraint_name == "idx_agent_admin_tokens_live_name":
                    raise AdminTokenNameTaken(name) from None
                raise
            row = await conn.fetchrow(f"{_SELECT} WHERE t.id = $1", token_id)
            recorded = await insert_audit_row(
                conn,
                action="agent.admin_token.create",
                actor_id=actor_id,
                admin_ip=admin_ip,
                target_user_id=owner_account_id,
                details={
                    "token_id": token_id,
                    "name": name,
                    "scope": scope,
                    "expires_at": row["expires_at"].isoformat(),
                },
            )
            if recorded is None:
                # Raised inside the transaction: the token goes with its row.
                raise AdminTokenAuditFailed("agent.admin_token.create")
        return dict(row)

    async def list_tokens(self) -> list[dict[str, Any]]:
        """Every token, newest first (see the port)."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_SELECT} ORDER BY t.created_at DESC, t.id DESC LIMIT $1", LIST_LIMIT
            )
        return [dict(row) for row in rows]

    async def revoke_token(
        self, *, token_id: str, actor_id: str, admin_ip: str
    ) -> dict[str, Any] | None:
        """Revoke a token with its audit row; an already revoked one is left as it is."""
        async with self._pool.acquire() as conn, conn.transaction():
            revoked = await conn.fetchval(_REVOKE_SQL, token_id, actor_id)
            row = await conn.fetchrow(f"{_SELECT} WHERE t.id = $1", token_id)
            if row is None:
                return None
            if revoked is not None:
                recorded = await insert_audit_row(
                    conn,
                    action="agent.admin_token.revoke",
                    actor_id=actor_id,
                    admin_ip=admin_ip,
                    target_user_id=row["owner_account_id"],
                    details={"token_id": token_id, "name": row["name"]},
                )
                if recorded is None:
                    # Raised inside the transaction: the revocation goes with its row.
                    raise AdminTokenAuditFailed("agent.admin_token.revoke")
        return dict(row)

    async def token_by_hash(self, token_hash: bytes) -> dict[str, Any] | None:
        """The token a presented secret names (see the port)."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(_BY_HASH_SQL, token_hash)
        return dict(row) if row is not None else None

    async def note_token_use(self, *, token_id: str, address: str, since: datetime) -> None:
        """Record the token's last use, unless a recent one from the address already is."""
        async with self._pool.acquire() as conn:
            await conn.execute(_USE_SQL, token_id, address, since)

    async def record_shared_token_use(
        self,
        *,
        admin_ip: str,
        user_agent_hash: str | None,
        details: dict[str, Any],
        window_s: int,
    ) -> SharedUseRecord | None:
        """Record a use of the shared token, once per client per window (see the port).

        A row that cannot be written is still counted as a failed audit write,
        which commits; ``None`` then tells the caller to try again.
        """
        if user_agent_hash is not None:
            details = {**details, "user_agent_hash": user_agent_hash}
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(_SHARED_USE_LOCK_SQL, admin_ip, user_agent_hash)
            if await conn.fetchval(
                _RECENT_SHARED_USE_SQL,
                SHARED_ADMIN_TOKEN_ACTOR,
                float(window_s),
                admin_ip,
                user_agent_hash,
            ):
                return "covered"
            row_id = await insert_audit_row(
                conn,
                action="agent.admin_token.shared_use",
                actor_id=SHARED_ADMIN_TOKEN_ACTOR,
                admin_ip=admin_ip,
                details=details,
            )
        return None if row_id is None else "recorded"

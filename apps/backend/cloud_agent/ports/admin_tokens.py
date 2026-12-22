"""Port: named admin tokens, and the record of the shared token's uses.

A named admin token is kept by the keyed hash of its secret, never the secret
(:func:`cloud_agent.accounts.tokens.admin_token_hash`). What one may reach is
:mod:`cloud_agent.domain.admin_tokens`; ``verify_admin_access`` asks this port
for the token a request presents.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from datetime import datetime

#: What recording a use of the shared ``ADMIN_TOKEN`` came to: a new row, or a
#: recent row that already covers the use. ``None`` means no row was written.
SharedUseRecord = Literal["recorded", "covered"]


class AdminTokenNameTaken(Exception):
    """Another unrevoked token has this name, ignoring case."""


class AdminTokenAuditFailed(Exception):
    """A token's creation or revocation could not be recorded, so it was not made.

    The change and its audit row are one transaction: when the row cannot be
    written, the change rolls back with it.
    """


class AdminTokenRepository(Protocol):
    """Port: named admin tokens."""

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
        """Store a new token and its ``agent.admin_token.create`` audit row together.

        ``key_fingerprint`` is the fingerprint of the key ``token_hash`` was
        made with (:func:`cloud_agent.accounts.tokens.admin_token_key_fingerprint`).

        Returns:
            The token as :meth:`list_tokens` reads it.

        Raises:
            AdminTokenNameTaken: An unrevoked token already has the name.
            AdminTokenAuditFailed: The audit row could not be written; no token
                was stored.
        """
        ...

    async def list_tokens(self) -> list[dict[str, Any]]:
        """Every token, newest first, revoked and expired ones included.

        Returns:
            Rows with ``id``, ``name``, ``purpose``, ``scope``,
            ``owner_account_id``, ``owner_label`` (the owner's name as the
            Audit log gives it), ``owner_deleted``, ``key_fingerprint``,
            ``created_at``, ``created_by``, ``expires_at``, ``revoked_at``,
            ``revoked_by``, ``last_used_at``, ``last_used_ip`` and ``now``
            (the database's clock, which expiry is measured by).
        """
        ...

    async def revoke_token(
        self, *, token_id: str, actor_id: str, admin_ip: str
    ) -> dict[str, Any] | None:
        """Revoke a token, with its ``agent.admin_token.revoke`` audit row.

        A token already revoked is returned as it is, and nothing is recorded.

        Returns:
            The token as :meth:`list_tokens` reads it, or ``None`` when there
            is no such token.

        Raises:
            AdminTokenAuditFailed: The audit row could not be written; the
                token was not revoked.
        """
        ...

    async def token_by_hash(self, token_hash: bytes) -> dict[str, Any] | None:
        """The token a presented secret names, revoked or expired, or ``None``.

        Returns:
            ``id``, ``name``, ``scope``, ``owner_account_id``, ``expires_at``,
            ``revoked_at``, ``last_used_at``, ``last_used_ip`` and ``now``.
        """
        ...

    async def note_token_use(self, *, token_id: str, address: str, since: datetime) -> None:
        """Record that the token was used from ``address``.

        Written only when the last use recorded is older than ``since`` or came
        from another address, so a script that polls does not write a row on
        every request.
        """
        ...

    async def record_shared_token_use(
        self,
        *,
        admin_ip: str,
        user_agent_hash: str | None,
        details: dict[str, Any],
        window_s: int,
    ) -> SharedUseRecord | None:
        """Record a use of the shared ``ADMIN_TOKEN``, once per client per window.

        A client is its address, or, for an address that is no one client's
        own (a proxy's, a tunnel's or none), its address and
        ``user_agent_hash``, which the row's details then carry. Writes an
        ``agent.admin_token.shared_use`` audit row unless one for the same
        client was written in the last ``window_s`` seconds; the check and the
        write hold a lock on that client, so two control planes never both
        write one.

        Returns:
            ``"recorded"`` for a new row, ``"covered"`` when a recent row
            already records the use, and ``None`` when the row could not be
            written: the failure is logged and counted, and the next use should
            try again.
        """
        ...


__all__ = [
    "AdminTokenAuditFailed",
    "AdminTokenNameTaken",
    "AdminTokenRepository",
    "SharedUseRecord",
]

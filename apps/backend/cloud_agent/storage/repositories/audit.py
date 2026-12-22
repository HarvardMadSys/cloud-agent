"""Postgres implementation of the admin audit trail port.

The row itself is written by
:func:`cloud_agent.storage._sql.admin_audit.insert_audit_row`, the same
statement the repositories that record inside their own transactions use.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.ports.audit import AuditRepository
from cloud_agent.storage._sql.admin_audit import insert_audit_row

if TYPE_CHECKING:
    from typing import Any

    import asyncpg


class PostgresAuditRepository(AuditRepository):
    """The admin audit trail: recorded, never read back."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def record_admin_action(
        self,
        *,
        action: str,
        actor_id: str,
        admin_ip: str,
        target_user_id: str | None = None,
        details: dict[str, Any] | None = None,
        success: bool = True,
        reason: str | None = None,
    ) -> int | None:
        async with self._pool.acquire() as conn:
            return await insert_audit_row(
                conn,
                action=action,
                actor_id=actor_id,
                admin_ip=admin_ip,
                target_user_id=target_user_id,
                details=details,
                success=success,
                reason=reason,
            )

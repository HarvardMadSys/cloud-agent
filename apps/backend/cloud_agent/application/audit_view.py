"""Who acted in a row of the audit trail, as the admin pages name them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.audit import actor_account_id, actor_token_id
from cloud_agent.schemas.audit import AuditActorToken

if TYPE_CHECKING:
    from collections.abc import Mapping


def audit_actor(row: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of :class:`~cloud_agent.schemas.audit.AdminAuditActor`."""
    actor_id = row.get("actor_id")
    token_id = actor_token_id(actor_id)
    return {
        "actor_id": actor_id,
        "actor_type": row["actor_type"],
        "actor_account_id": actor_account_id(actor_id),
        "actor_label": row.get("actor_label"),
        "actor_deleted": bool(row.get("actor_deleted")),
        "actor_erased": bool(row.get("actor_erased")),
        "actor_token": None
        if token_id is None
        else AuditActorToken(
            id=token_id,
            name=row.get("actor_token_name"),
            owner_account_id=row.get("actor_token_owner_id"),
        ),
    }

"""Whose connection a turn's model calls went through."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_shared.model_connections import is_operator_connection_id

if TYPE_CHECKING:
    from cloud_agent.domain.usage_sums import UsageSource


def usage_source(connection_id: object) -> UsageSource | None:
    """Whose connection a turn named: ``None`` for a turn that named none."""
    if not connection_id:
        return None
    return "provided" if is_operator_connection_id(connection_id) else "personal"

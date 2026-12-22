"""Where a new task starts: the owner's newest turn's model and connection, never a guess.

There is no "first model in the list" fallback: the model decides cost, speed and capability.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cloud_agent.schemas.model_preferences import ModelPreferenceView


def resolve_connection_default(
    preference: ModelPreferenceView,
    connections: list[dict[str, object]],
) -> tuple[str, str] | None:
    """``(model, connection_id)`` of the last turn while still enabled and listed, else None."""
    connection_id = preference.last_model_connection_id
    if not connection_id or not preference.last_model:
        return None
    for connection in connections:
        listed = connection.get("models")
        if (
            connection.get("id") == connection_id
            and connection.get("enabled")
            and isinstance(listed, list)
            and preference.last_model in listed
        ):
            return preference.last_model, connection_id
    return None

"""An event as the runner uploads it, at a time that is always the same."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cloud_agent_host import control_plane_client
from cloud_agent_host.stream_redaction import Row

OCCURRED_AT = datetime(2026, 1, 1, tzinfo=UTC)


def event_json(event_type: str, payload: Any, event_seq: int) -> bytes:
    """The body part one masked event takes in an upload."""
    return control_plane_client._event_json(Row(event_type, payload, OCCURRED_AT), event_seq)

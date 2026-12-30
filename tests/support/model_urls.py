"""The base URL a test's launch hands a runtime, typed as production types it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.cli_connection import connection_base_url
from cloud_agent_shared.model_connections import runtime_protocol

if TYPE_CHECKING:
    from cloud_agent_host.cli_connection import ExactBaseUrl


def connection_url(runtime_id: str, origin: str = "https://gw.example") -> ExactBaseUrl:
    """A model connection ``runtime_id`` speaks to."""
    return connection_base_url(f"{origin}/v1", runtime_protocol(runtime_id) or "")

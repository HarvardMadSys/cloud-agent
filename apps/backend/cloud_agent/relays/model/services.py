"""The services that the model relay's routes keep in memory for themselves alone.

``app.py`` adds them when the listener starts, to what `cloud_agent.workers.process_services` holds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent.workers.process_services import ListenerServices

if TYPE_CHECKING:
    import httpx

    from cloud_agent.relays.model.key_checks import KeyChecks


@dataclass(frozen=True, kw_only=True)
class ModelRelayServices(ListenerServices):
    """What the model relay has."""

    #: Its own client, pinned to addresses checked as public.
    upstream: httpx.AsyncClient
    #: The checks of connection keys that its requests share.
    key_checks: KeyChecks

"""The services of the listeners whose routes keep something in memory for themselves alone.

``app.py`` adds it when the listener starts, to what `cloud_agent.workers.process_services` holds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent.workers.process_services import ListenerServices, MainServices

if TYPE_CHECKING:
    import httpx

    from cloud_agent.api._admitted_bodies import LargeBodies
    from cloud_agent.api._model_relay_key import KeyChecks
    from cloud_agent.application.chat_terminals import TerminalAccess


@dataclass(frozen=True, kw_only=True)
class ApiServices(MainServices):
    """What the owner and admin API has."""

    #: When each client was last seen to use the shared admin token, by the monotonic clock.
    shared_token_uses: dict[str, float]
    #: The last confirmed access behind each open terminal.
    terminal_access: TerminalAccess
    #: The places for large request bodies.
    large_bodies: LargeBodies


@dataclass(frozen=True, kw_only=True)
class ModelRelayServices(ListenerServices):
    """What the model relay has."""

    #: Its own client, pinned to addresses checked as public.
    upstream: httpx.AsyncClient
    #: The checks of connection keys that its requests share.
    key_checks: KeyChecks

"""A host of the whole control plane whose turns are real processes.

:func:`configure` sets up this process for a control plane over the test database.
:class:`TurnHost` enrolls one host with it, and claims and starts turns with the host's own code.
Each turn runs in a :mod:`tests.support.turn_process`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
from tests.support.db import db_config
from tests.support.local_accounts import LOCAL_SECRET
from tests.support.model_connections import use_test_cipher

from cloud_agent.accounts.config import ENV_LOCAL_SESSION_SECRET
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.tokens import mint_host_token
from cloud_agent_host.service import turn_launch
from cloud_agent_host.service.host_control import claim_payload
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    import pytest

    from cloud_agent.storage.assembly import Storage
    from cloud_agent_host.service.host_runtime import LaunchResult

HOST = "a-host"
MANAGER_TOKEN = "sandbox-manager-secret"
_IMAGE = "sha256:shared-image"
_TURN_ARGV = turn_launch.turn_argv
_CAPABILITIES = [SHARED_SANDBOX_CAPABILITY, shared_deployment_capability("a-deployment")]


def configure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set up a control plane here, and have a host start :mod:`tests.support.turn_process`."""
    dsn = "postgresql://{user}:{password}@{host}:{port}/{database}".format(**db_config())
    for name, value in {
        "AGENT_DATABASE_URL": dsn,
        "AGENT_CONTROL_TOKEN_SECRET": "a-control-secret-of-at-least-32-bytes",
        "AGENT_SETTINGS_ENCRYPTION_KEY": "a-settings-key-of-at-least-32-bytes",
        "AGENT_SANDBOX_MANAGER_TOKEN": MANAGER_TOKEN,
        "ADMIN_TOKEN": "an-admin-token-of-at-least-32-bytes",
        ENV_LOCAL_SESSION_SECRET: LOCAL_SECRET,
    }.items():
        monkeypatch.setenv(name, value)
    use_test_cipher(monkeypatch)
    # Its first refresh reads a public directory.
    monkeypatch.setattr(McpCatalog, "refresh", AsyncMock())
    monkeypatch.setattr(
        sandbox_manager_routing, "sandbox_manager_token", lambda *, host: MANAGER_TOKEN
    )
    monkeypatch.setattr(turn_launch, "turn_argv", turn_process_argv)


def turn_process_argv(handover_fd: int, **turn: Any) -> list[str]:
    """The command line of a turn, which runs in a :mod:`tests.support.turn_process`."""
    argv = _TURN_ARGV(handover_fd, **turn)
    argv[argv.index("cloud_agent_host.runner")] = "tests.support.turn_process"
    return argv


class TurnHost:
    """One enrolled host that is ready for turns."""

    def __init__(self, base_url: str, credential: str) -> None:
        self.base_url = base_url
        self._credential = credential

    @classmethod
    async def enroll(cls, storage: Storage, *, base_url: str, manager_url: str) -> TurnHost:
        credential = mint_host_token(host=HOST)
        await storage.host_pool.register_host(
            host=HOST,
            credential_hash=hash_secret(credential),
            capabilities=_CAPABILITIES,
            slots_total=4,
            sandbox_manager_url=manager_url,
        )
        await storage.host_pool.record_host_heartbeat(
            host=HOST, capabilities=_CAPABILITIES, sandbox_image_digest=_IMAGE
        )
        return cls(base_url, credential)

    def claim(self, *, lease_ttl_s: float = 600) -> dict[str, Any] | None:
        """The turn that waits, if this host may have it now."""
        with httpx.Client() as client:
            return claim_payload(
                base_url=self.base_url,
                host_credential=self._credential,
                worker_id="a-worker",
                lease_ttl=lease_ttl_s,
                attestation={
                    "sandbox_image_digest": _IMAGE,
                    "runner_capabilities": _CAPABILITIES,
                    "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
                    "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
                },
                client=client,
            )

    def launch(self, claim: dict[str, Any]) -> LaunchResult:
        """Start the process of a claimed turn."""
        return turn_launch.spawn_turn(
            claim, base_url=self.base_url, worker_id="a-worker", host=HOST
        )

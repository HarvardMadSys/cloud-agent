"""The compute runtime's configuration, and the resolver for its secret references.

Deployment profiles are registered through Admin and stored encrypted; the
control plane selects an available one by default, and API clients may name one
explicitly. Browser requests cannot supply shell fragments, environment files,
bundle paths, or deployment credentials.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from cloud_agent.providers.compute.compute_secrets import (
    ComputeSecretError,
    StoredDeploymentResolver,
)
from cloud_agent.settings import integer_setting, public_api_url, setting_env, text_setting

if TYPE_CHECKING:
    from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore

ENV_CLOUDLAB_API_URL = "AGENT_CLOUDLAB_API_URL"
ENV_REGISTRATION_URL = "AGENT_COMPUTE_REGISTRATION_URL"
REGISTRATION_PATH = "/v1/compute/node-registrations"


def registration_url() -> str:
    """Where a new node posts its host keys: explicit, or the public API origin.

    Falls back to ``AGENT_PUBLIC_API_URL`` (as MCP OAuth does), never request
    headers. Only HTTPS qualifies: the node authenticates the control plane by
    its certificate before sending the token.
    """
    explicit = (setting_env(ENV_REGISTRATION_URL) or "").strip()
    if explicit:
        return explicit if urlsplit(explicit).scheme == "https" else ""
    base = public_api_url()
    if urlsplit(base).scheme != "https":
        return ""
    return base + REGISTRATION_PATH


@dataclass(frozen=True)
class ComputeConfiguration:
    """The compute runtime's endpoints and cadences, never accepted through the Admin API."""

    cloudlab_api_url: str = ""
    registration_url: str = ""
    poll_seconds: int = 30
    observation_seconds: int = 120
    admin_settings: bool = field(default=False, repr=False, compare=False)

    def with_runtime_settings(self) -> ComputeConfiguration:
        """Adopt the administrator's operational settings at request time."""
        return replace(self, admin_settings=True)

    @classmethod
    def from_env(cls) -> ComputeConfiguration:
        """The endpoints the environment names, before Admin settings apply."""
        return cls(
            cloudlab_api_url=os.environ.get(ENV_CLOUDLAB_API_URL, ""),
            registration_url=registration_url(),
        )


def current_cloudlab_api_url(configuration: ComputeConfiguration) -> str:
    """Resolve the endpoint at request time for the production compute runtime."""
    if configuration.admin_settings:
        return text_setting("compute.cloudlab_api_url", configuration.cloudlab_api_url).strip()
    return configuration.cloudlab_api_url


def current_registration_url(configuration: ComputeConfiguration) -> str:
    """Use the saved callback setting, including its sign-in-derived default."""
    if configuration.admin_settings:
        return registration_url()
    return configuration.registration_url


def current_poll_seconds(configuration: ComputeConfiguration) -> int:
    """Read the scheduler cadence; explicit injected configurations stay fixed."""
    if configuration.admin_settings:
        return integer_setting("compute.poll_seconds", configuration.poll_seconds)
    return configuration.poll_seconds


def current_observation_seconds(configuration: ComputeConfiguration) -> int:
    """Read the inspection cadence; explicit injected configurations stay fixed."""
    if configuration.admin_settings:
        return integer_setting("compute.observation_seconds", configuration.observation_seconds)
    return configuration.observation_seconds


class ComputeSecretResolver:
    """Resolve Admin-registered profile references and registered connection IDs."""

    def __init__(self, connections: ComputeSecretStore) -> None:
        self.connections = connections
        self._stored = StoredDeploymentResolver(connections.repository, connections)

    async def resolve(self, ref: str) -> str:
        """Resolve a stored profile's value, or a registered connection's credential."""
        if ref.startswith(StoredDeploymentResolver.PREFIX):
            return await self._stored.resolve(ref)
        return await self.connections.resolve(ref)

    async def bundle(self, ref: str) -> bytes:
        """Resolve a bundle registered through the trusted Admin profile API."""
        if not ref.startswith(StoredDeploymentResolver.PREFIX):
            raise ComputeSecretError("deployment bundle reference is invalid")
        return await self._stored.bundle(ref)

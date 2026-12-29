"""The MCP servers a member runs inside the sandbox, behind its MCP gateway."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override

from cloud_agent_host.launch.facet import LaunchFacet
from cloud_agent_host.sandbox_mcp import admit_sandbox_mcp

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.launch.facet import PrepareContext
    from cloud_agent_shared.environment import BoundEnvironment
    from cloud_agent_shared.sandbox_mcp import SandboxMcpServer


@dataclass(frozen=True)
class SandboxMcpFacet(LaunchFacet):
    """The servers, and what admitting them takes; to the CLI they are ``mcp`` like the relay's."""

    servers: tuple[SandboxMcpServer, ...]
    # Named among the relay facet's secrets, so not here.
    relay_credential: str = field(repr=False)
    relay_url: str
    # For the servers' ${NAME} references.
    environment: BoundEnvironment | None = field(repr=False)
    thread_id: str = ""

    @override
    def fingerprint(self) -> Mapping[str, object]:
        return {"mcp": self.servers}

    @property
    def decides_configuration(self) -> bool:
        """Whether :meth:`admit` can answer that servers are served; without any it only revokes."""
        return bool(self.servers)

    @override
    def prepare(self, context: PrepareContext) -> None:
        self.admit(context)

    def admit(self, context: PrepareContext) -> bool:
        """Admit its sandbox MCP servers, or remove an earlier launch's; whether they are served.

        A CLI told of a server that is not served would send its MCP credential to
        whatever holds the gateway's address.
        """
        return admit_sandbox_mcp(
            context.commands,
            context.spec,
            slot_id=context.slot_id,
            credential=self.relay_credential,
            servers=self.servers,
            environment=self.environment.values("runtime") if self.environment else {},
            mcp_base_url=self.relay_url,
            thread_id=self.thread_id,
        )

    @override
    def secrets(self) -> dict[str, str]:
        return {name: value for server in self.servers for name, value in server.secrets().items()}

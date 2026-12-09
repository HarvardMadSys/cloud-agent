"""The MCP servers a member runs inside the sandbox, behind its MCP gateway."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override

from cloud_agent_host.launch.facet import LaunchFacet
from cloud_agent_host.sandbox_mcp import admit_sandbox_mcp, gateway_token

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.launch.facet import PrepareContext
    from cloud_agent_shared.environment import BoundEnvironment
    from cloud_agent_shared.sandbox_mcp import SandboxMcpServer


@dataclass(frozen=True)
class SandboxMcpFacet(LaunchFacet):
    """The servers, and what admitting them takes: the relay's credential and address.

    Reported under the relay's name, ``mcp``: to the CLI both are its MCP
    servers, fixed at process start.

    Its trusted step is :meth:`admit`, not ``prepare``: it runs before the
    launch context is built, because its outcome decides whether the CLI is
    told of the gateway at all.
    """

    servers: tuple[SandboxMcpServer, ...]
    # The gateway reports a server's tools to the relay with the relay's
    # credential, at the relay's address, and the CLI's gateway token is
    # derived from it. The relay's facet names that credential among its
    # secrets; this one names the token.
    relay_credential: str = field(repr=False)
    relay_url: str
    # The chat's environment, for the servers' ${NAME} references.
    environment: BoundEnvironment | None = field(repr=False)
    # The chat the servers run for, which the gateway names in its incident reports.
    thread_id: str = ""

    @property
    def token(self) -> str:
        """The token this launch's CLI opens the gateway with; empty without servers."""
        return gateway_token(self.relay_credential) if self.servers else ""

    @override
    def fingerprint(self) -> Mapping[str, object]:
        return {"mcp": self.servers}

    def admit(self, context: PrepareContext) -> str:
        """Admit the servers, or remove an earlier launch's; the token once they are served.

        Empty when there are none or any step failed: the member then starts
        without them, never without its turn (admit_sandbox_mcp). The gateway
        starts before the slot's runner.
        """
        return admit_sandbox_mcp(
            context.manager,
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
        values = {
            name: value for server in self.servers for name, value in server.secrets().items()
        }
        if self.token:
            values["sandbox_mcp_token"] = self.token
        return values

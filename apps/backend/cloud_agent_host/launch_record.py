"""Everything needed to open one member process, excluding its prompt.

The runner sends it to the sandbox manager (``asdict``). The steps of a launch and each CLI's own
steps read it, so it imports nothing else of the host.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from cloud_agent_shared.plugins import validate_sandbox_plugins

if TYPE_CHECKING:
    from cloud_agent_shared.environment import BoundEnvironment
    from cloud_agent_shared.kept_logins import KeptLogin
    from cloud_agent_shared.sandbox_mcp import SandboxMcpServer


@dataclass(frozen=True)
class LaunchRecord:
    """The values of one launch. A launch itself is a ``ResidentLaunch``, which adds its facets."""

    thread_id: str
    runtime_id: str
    runtime_version: str | None
    native_session_id: str | None
    model: str
    reasoning_effort: str | None
    # The owner connection's own key, or the relay's placeholder.
    credential: str | None = field(repr=False)
    mcp_server_ids: tuple[str, ...] = ()
    mcp_base_url: str = ""
    mcp_credential: str = field(default="", repr=False)
    # Behind the sandbox's MCP gateway (cloud_agent_host.sandbox_mcp).
    sandbox_mcp_servers: tuple[SandboxMcpServer, ...] = ()
    slot_id: int = 0
    residency_generation: int = 0
    plugins: tuple[dict[str, str], ...] = ()
    # The residency's GitHub relay placeholder (``agh.``): only in this member's
    # environment, never in shared workspace or image config.
    github_credential: str = field(default="", repr=False)
    github_repo: str = ""
    github_repositories: tuple[tuple[str, str], ...] = ()
    # The owner as commit author, and the co-author line for the agent.
    git_author_name: str = ""
    git_author_email: str = ""
    git_coauthor: str = ""
    environment: BoundEnvironment | None = field(default=None, repr=False)
    # The owner's model connection: its exact Base URL, protocol and
    # ``<connection>@<revision>``, which tells a rotated key's process apart.
    inference_base_url: str = ""
    inference_protocol: str = ""
    inference_source: str = ""
    # The CLI's own protocol when the member reaches the connection through its
    # compatibility helper; empty is direct.
    inference_client_protocol: str = ""
    # The helper's loopback token (``ModelConnectionAccess.local_token``): part of reuse
    # identity, so a process never holds a token the turn's redactor does not mask.
    inference_local_token: str = field(default="", repr=False)
    # ``"1"`` on a provided connection: the URL is this host's model relay and
    # ``credential`` the residency's placeholder for it, never a provider key.
    inference_relayed: str = ""
    # ``"1"`` on its owner's own vendor sign-in: the URL is the vendor's own origin, which
    # the CLI is not given, and ``credential`` is empty.
    inference_subscription: str = ""
    # The model's context size in tokens, for a CLI that has to be told it.
    inference_context_length: int | None = None
    # What the deployment keeps of the owner's sign-in, taken into the member's login dir
    # before a new process starts; a live one serves a turn whatever is kept now.
    kept_login: KeptLogin | None = field(default=None, repr=False)
    # Whether the deployment keeps the sign-in. Told apart from ``kept_login``, which is left out
    # after a sign-in in this chat: what the owner reads depends on it.
    keeps_sign_in: bool = False
    # Whether the process only makes a fork, on the connection of the turn forked from. The chat
    # itself may run on another one, so its history stays as it is. Decided on the host.
    only_forks: bool = False

    def __post_init__(self) -> None:
        if not self.thread_id or not self.runtime_id or not self.model:
            raise ValueError("resident launch identity, runtime, and model are required")
        if not (self.inference_source and self.inference_base_url and self.inference_protocol):
            raise ValueError(
                "a resident runs on its owner's model connection: URL, protocol and source"
            )
        if bool(self.inference_client_protocol) != bool(self.inference_local_token):
            raise ValueError("a translated launch, and only one, carries its member's token")
        if self.inference_subscription and (
            self.credential or self.inference_relayed or self.inference_client_protocol
        ):
            raise ValueError("a subscription launch carries no key, relay or translation")
        if self.kept_login is not None and (
            not self.inference_subscription or self.kept_login.runtime != self.runtime_id
        ):
            raise ValueError("a kept sign-in comes only with its own agent's subscription")
        if self.slot_id < 0:
            raise ValueError("resident slot id cannot be negative")
        if self.residency_generation < 0:
            raise ValueError("residency generation cannot be negative")
        object.__setattr__(
            self,
            "plugins",
            tuple(validate_sandbox_plugins(self.runtime_id, self.plugins)),
        )

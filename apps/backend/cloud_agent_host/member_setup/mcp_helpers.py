"""Refresh this host's MCP adapters, sandbox MCP program and fork helper in retained containers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from cloud_agent_host.member_setup.install_locks import install_lock
from cloud_agent_host.member_setup.trusted_files import install_trusted_file
from cloud_agent_shared.shared_protocol import FORK_HELPER

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands

#: The program that is the sandbox MCP gateway and runner, in the guest.
GATEWAY = "/usr/local/bin/cloud-agent-mcp"
_HELPERS = {
    "pi": ("pi-freeinference", "pi-mcp-bridge.ts", "provider-refusals.ts"),
    "opencode": (
        "opencode-freeinference",
        "opencode-summary-pieces.ts",
        "provider-refusals.ts",
        "http-agent-live-bridge",
    ),
    "kilo": ("kilo-freeinference", "provider-refusals.ts", "http-agent-live-bridge"),
}


@dataclass(frozen=True)
class _Helper:
    """One helper as this host ships it, and where it goes in the guest."""

    target: str
    mode: int
    content: bytes

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    @property
    def key(self) -> str:
        """Its path and content, as a proven container remembers them found."""
        return f"{self.target}@sha256:{self.digest}"


def _shipped(names: tuple[str, ...]) -> list[_Helper]:
    """The helpers of these names, each read once from this host's copy."""
    source_root = Path("/usr/local/libexec/mcp-runtime")
    if not source_root.is_dir():
        # A source checkout.
        source_root = Path(__file__).resolve().parents[4] / "deploy/sandbox"
    helpers = []
    for name in names:
        directory = "/usr/local/libexec" if name.endswith(".ts") else "/usr/local/bin"
        mode = 0o444 if name.endswith(".ts") else 0o555
        helpers.append(_Helper(f"{directory}/{name}", mode, (source_root / name).read_bytes()))
    return helpers


def _helpers(runtime: str) -> list[_Helper]:
    """``runtime``'s adapters."""
    return _shipped(_HELPERS.get(runtime, ()))


def install_mcp_helpers_once(
    commands: SandboxCommands, spec: ChatSandboxSpec, runtime: str
) -> None:
    """Install ``runtime``'s MCP adapters."""
    _install_once(commands, spec, _helpers(runtime), what=f"{runtime} MCP adapter")


def install_sandbox_mcp_once(commands: SandboxCommands, spec: ChatSandboxSpec) -> None:
    """Install the program that is the sandbox MCP gateway and runner. One that is up stays up."""
    _install_once(commands, spec, _shipped((Path(GATEWAY).name,)), what="sandbox MCP program")


def install_fork_helper_once(commands: SandboxCommands, spec: ChatSandboxSpec) -> None:
    """Install the helper that forks a Claude session. It needs the image's Agent SDK."""
    _install_once(commands, spec, _shipped((FORK_HELPER,)), what="fork helper")


def _install_once(
    commands: SandboxCommands, spec: ChatSandboxSpec, helpers: list[_Helper], *, what: str
) -> None:
    """Install ``helpers`` under the chat's install lock, once per container.

    No member can change one, so a helper found with its content in the container
    ``spec``'s last proof verified is not looked for again, until this host ships
    other content.
    """
    proven = commands.exact.proven.get(spec)
    missing = [
        helper for helper in helpers if not commands.exact.proven.holds_helper(proven, helper.key)
    ]
    if missing:
        with install_lock(spec.container_name):
            for helper in missing:
                directory, name = helper.target.rsplit("/", 1)
                # Whatever content this path was known to hold is about to be replaced.
                commands.exact.proven.forget_helpers(proven, f"{helper.target}@")
                install_trusted_file(
                    commands,
                    spec,
                    directory=directory,
                    name=name,
                    content=helper.content,
                    mode=helper.mode,
                    what=what,
                )
                commands.exact.proven.note_helper(proven, helper.key)

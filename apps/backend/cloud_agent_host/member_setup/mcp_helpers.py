"""Refresh immutable MCP adapters in retained containers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from cloud_agent_host.member_setup.install_locks import install_lock
from cloud_agent_host.member_setup.trusted_files import install_trusted_file

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec

_HELPERS = {
    "pi": ("pi-freeinference", "pi-mcp-bridge.ts"),
    "opencode": ("opencode-freeinference", "http-agent-live-bridge"),
    "kilo": ("kilo-freeinference", "http-agent-live-bridge"),
}


@dataclass(frozen=True)
class _Helper:
    """One adapter as this host ships it, and where it goes in the guest."""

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


def _helpers(runtime: str) -> list[_Helper]:
    """``runtime``'s adapters, each read once from this host's copy."""
    source_root = Path("/usr/local/libexec/mcp-runtime")
    if not source_root.is_dir():
        # A source checkout.
        source_root = Path(__file__).resolve().parents[4] / "deploy/sandbox"
    helpers = []
    for name in _HELPERS.get(runtime, ()):
        directory = "/usr/local/libexec" if name.endswith(".ts") else "/usr/local/bin"
        mode = 0o444 if name.endswith(".ts") else 0o555
        helpers.append(_Helper(f"{directory}/{name}", mode, (source_root / name).read_bytes()))
    return helpers


def install_mcp_helpers_once(
    manager: ChatSandboxManager, spec: ChatSandboxSpec, runtime: str
) -> None:
    """Install ``runtime``'s adapters under the chat's install lock, once per container.

    No member can change one, so an adapter found with its content in the container
    ``spec``'s last proof verified is not looked for again, until this host ships
    other content.
    """
    proven = manager.exact.proven.get(spec)
    missing = [
        helper
        for helper in _helpers(runtime)
        if not manager.exact.proven.holds_helper(proven, helper.key)
    ]
    if missing:
        with install_lock(spec.container_name):
            for helper in missing:
                directory, name = helper.target.rsplit("/", 1)
                # Whatever content this path was known to hold is about to be replaced.
                manager.exact.proven.forget_helpers(proven, f"{helper.target}@")
                install_trusted_file(
                    manager,
                    spec,
                    directory=directory,
                    name=name,
                    content=helper.content,
                    mode=helper.mode,
                    what=f"{runtime} MCP adapter",
                )
                manager.exact.proven.note_helper(proven, helper.key)

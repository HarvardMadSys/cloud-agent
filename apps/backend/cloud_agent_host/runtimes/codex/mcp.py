"""Install Codex's system MCP allowlist inside the retained sandbox.

The guest root writes only system policy; member credentials stay in the private launch
environment. The allowlist names the relay, as ``session``, and the sandbox's MCP gateway,
as ``sandbox``, whose address is the same in every sandbox: naming it never changes a
policy a sibling Codex member runs against.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_mcp import SANDBOX_MCP_URL as SANDBOX_MCP_URL

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands


def relay_endpoint(base_url: str) -> str:
    """Validate the trusted deployment URL and name its merged MCP endpoint."""
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(ord(char) < 32 for char in base_url)
    ):
        raise ValueError("Codex MCP needs a valid deployment relay URL")
    return base_url.rstrip("/").removesuffix("/v1") + "/v1/agent/mcp"


def install_policy_argv(endpoint: str, python: str = "/usr/bin/python3") -> list[str]:
    """The guest-root command that installs the policy for ``endpoint``."""
    return [python, "-I", "-c", INSTALL_POLICY, endpoint, SANDBOX_MCP_URL]


def install_mcp_policy(commands: SandboxCommands, spec: ChatSandboxSpec, base_url: str) -> None:
    """Allow only this deployment's relay before starting a Codex member."""
    endpoint = relay_endpoint(base_url)
    result = commands.exec_capture(
        spec,
        install_policy_argv(endpoint),
        workdir="/",
        timeout_s=20,
        user_uid=0,
        user_gid=0,
    )
    if result.returncode != 0:
        raise SandboxError("could not install the isolated Codex MCP relay policy")


# Run as guest root by the trusted host, never through repository code. The directories and
# the policy must be root-owned and unwritable by members, and the replacement is atomic,
# so simultaneous member launches are safe.
INSTALL_POLICY = r"""
import json
import os
import stat
import sys
import tempfile
import tomllib

POLICY_DIRECTORIES = ("/etc", "/etc/codex")
POLICY = "/etc/codex/requirements.toml"
PROCESSES = "/proc"
OWNER_UID = 0

for directory in POLICY_DIRECTORIES:
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != OWNER_UID or info.st_mode & 0o022:
        raise RuntimeError("Codex policy directory is not protected")
info = os.lstat(POLICY)
if not stat.S_ISREG(info.st_mode) or info.st_uid != OWNER_UID or info.st_mode & 0o022:
    raise RuntimeError("Codex system policy is not protected")
SANDBOX_URL = sys.argv[2]
policy = (
    "[mcp_servers.session]\nidentity = { url = " + json.dumps(sys.argv[1]) + " }\n\n"
    "[mcp_servers.sandbox]\nidentity = { url = " + json.dumps(SANDBOX_URL) + " }\n"
)
with open(POLICY, encoding="utf-8") as handle:
    existing = handle.read()
if existing == policy:
    sys.exit(0)


def identity_url(servers, name):
    entry = servers.get(name)
    identity = entry.get("identity") if isinstance(entry, dict) else None
    if (
        isinstance(entry, dict)
        and set(entry) == {"identity"}
        and isinstance(identity, dict)
        and set(identity) == {"url"}
        and isinstance(identity["url"], str)
    ):
        return identity["url"]
    return None


def platform_relay_policy(document):
    # The relay URL of a policy this script wrote, or None for any other shape.
    servers = document.get("mcp_servers")
    if set(document) != {"mcp_servers"} or not isinstance(servers, dict):
        return None
    if set(servers) != {"session", "sandbox"}:
        return None
    if identity_url(servers, "sandbox") != SANDBOX_URL:
        return None
    return identity_url(servers, "session")


def codex_running():
    # The launching member's own processes are reaped already: this is a sibling's.
    for entry in os.listdir(PROCESSES):
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(PROCESSES, entry, "comm"), "rb") as handle:
                names = {handle.read().strip()}
            with open(os.path.join(PROCESSES, entry, "cmdline"), "rb") as handle:
                names.update(os.path.basename(arg) for arg in handle.read().split(b"\0")[:2])
        except OSError:
            continue
        if names & {b"codex", b"codex.js"}:
            return True
    return False


# The image ships an empty allowlist. Another is replaced only when it is this script's own
# and names the same relay, or one no running sibling Codex member still uses. Anything
# else is never widened or replaced.
document = tomllib.loads(existing)
if document.get("mcp_servers"):
    relay = platform_relay_policy(document)
    if relay is None:
        raise RuntimeError("retained Codex MCP policy is not the platform relay policy")
    if relay != sys.argv[1] and codex_running():
        raise RuntimeError("retained Codex MCP policy belongs to another relay")
fd, temporary = tempfile.mkstemp(prefix=".requirements-", dir=os.path.dirname(POLICY))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(policy)
        handle.flush()
        os.fsync(handle.fileno())
        os.fchmod(handle.fileno(), 0o644)
    os.replace(temporary, POLICY)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
"""

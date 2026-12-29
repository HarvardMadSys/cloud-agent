"""Upgrade retained Kilo executables from the deployment's trusted sandbox image."""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_exec import install_once
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.member_setup.tree_copy import has_root_marker, staged_tree

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands

#: The digest of the MCP isolation patch reviewed for each Kilo version. A pin bump adds an entry
#: here and never replaces one: a chat keeps the version its container was made with, and is
#: refused without its entry.
KILO_MCP_BUILDS = {
    "7.4.17": "1ea8a24628c39800cce5e592bd272cc8bb358f2b8ea07f92f2b96beef8bb2657",
}
#: The version today's sandbox image holds. A literal on purpose: bumping the shared pin fails
#: ``tests/unit/test_kilo_mcp.py`` until this follows it.
KILO_MCP_VERSION = "7.4.17"
KILO_MCP_PATCH_SHA256 = KILO_MCP_BUILDS[KILO_MCP_VERSION]

_ACTIVATE = r"""
import os
import stat
import sys
import tempfile

stage, target, expected = sys.argv[1:]
for directory in ("/opt", "/opt/runtimes", "/opt/runtimes/kilo", target, target + "/bin", stage):
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise RuntimeError("Kilo runtime directory is not protected")
with open(stage + "/mcp-isolation-patch.sha256", encoding="utf-8") as handle:
    if handle.read().strip() != expected:
        raise RuntimeError("Kilo runtime does not carry the reviewed isolation patch")
# OverlayFS cannot rename a directory from the image's lower layer. Keep the
# complete new build in the writable layer and atomically replace only the
# versioned executable links; sibling processes may still map the old binary.
build = "/opt/runtimes/kilo/.mcp-build-" + expected
if not os.path.exists(build):
    os.rename(stage, build)
else:
    info = os.lstat(build)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise RuntimeError("Kilo installed build is not protected")
for binary in ("kilo", "kilocode"):
    temporary = target + "/bin/.mcp-" + binary
    if os.path.lexists(temporary):
        os.unlink(temporary)
    os.symlink(build + "/bin/kilo", temporary)
    os.replace(temporary, target + "/bin/" + binary)
fd, temporary = tempfile.mkstemp(prefix=".mcp-marker-", dir=target)
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    handle.write(expected + "\n")
    handle.flush()
    os.fsync(handle.fileno())
    os.fchmod(handle.fileno(), 0o644)
os.replace(temporary, target + "/mcp-isolation-patch.sha256")
"""


def _marker(version: str) -> str:
    """The file that names the isolation patch a Kilo version's build carries."""
    return f"/opt/runtimes/kilo/{version}/mcp-isolation-patch.sha256"


def ensure_kilo_runtime_once(
    commands: SandboxCommands, spec: ChatSandboxSpec, version: str
) -> None:
    """Run :func:`ensure_kilo_runtime` under the chat's install lock, once per container.

    Only root can change the marker or the executables it vouches for, so once found it
    holds for the container's life. The digest is a constant of the version, so the path is the key.
    """
    install_once(
        commands, spec, _marker(version), lambda: ensure_kilo_runtime(commands, spec, version)
    )


def ensure_kilo_runtime(commands: SandboxCommands, spec: ChatSandboxSpec, version: str) -> None:
    """Install the patched same-version binary without touching member sessions.

    New images carry it. Into a retained container Docker copies only immutable
    executables from a stopped, networkless container of the deployment's image. The
    caller serializes this with other trusted runtime preparation. The image holds only
    its own version, so a chat on an earlier one runs only the reviewed build it has.
    """
    reviewed = KILO_MCP_BUILDS.get(version)
    if reviewed is None:
        raise SandboxError("Kilo runtime version has no reviewed MCP isolation build")
    prefix = f"/opt/runtimes/kilo/{version}"
    if has_root_marker(commands, spec, _marker(version), reviewed):
        return
    if version != KILO_MCP_VERSION:
        raise SandboxError(f"this chat's Kilo {version} lacks its reviewed MCP isolation patch")
    stage = f"/opt/runtimes/kilo/.mcp-install-{secrets.token_hex(8)}"
    with staged_tree(
        commands,
        spec,
        image=lambda: commands.backend.image,
        source=prefix,
        stage=stage,
        what="the deployment's Kilo runtime",
        copy_timeout_s=120,
    ):
        installed = commands.exec_capture(
            spec,
            [
                "/usr/bin/python3",
                "-I",
                "-c",
                _ACTIVATE,
                f"{stage}/{version}",
                prefix,
                reviewed,
            ],
            workdir="/",
            timeout_s=30,
            user_uid=0,
            user_gid=0,
        )
        if installed.returncode != 0:
            detail = installed.stderr.decode("utf-8", "replace").strip()[-500:]
            raise SandboxError(f"could not activate the retained Kilo MCP runtime: {detail}")

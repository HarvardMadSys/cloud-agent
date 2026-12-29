"""Install one root-owned, host-trusted file into a retained sandbox container.

The copy is staged under a random name, checked again as root-owned and then renamed
over the target, so a member never sees a partial file and cannot have planted the
one that runs.
"""

from __future__ import annotations

import hashlib
import io
import secrets
import tarfile
from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands


def install_trusted_file(
    commands: SandboxCommands,
    spec: ChatSandboxSpec,
    *,
    directory: str,
    name: str,
    content: bytes,
    mode: int,
    what: str,
) -> None:
    """Make ``directory/name`` exactly ``content``, root-owned with ``mode``."""
    current = commands.exact.require(spec)
    digest = hashlib.sha256(content).hexdigest()
    target = f"{directory}/{name}"
    probe = commands.exec_capture(
        spec,
        [
            "/bin/sh",
            "-c",
            'test "$(stat -c %u:%a "$1")" = "0:$3" && test "$(sha256sum "$1" | cut -d " " -f 1)" = "$2"',
            "sh",
            target,
            digest,
            f"{mode:o}",
        ],
        workdir="/",
        timeout_s=20,
        user_uid=0,
        user_gid=0,
    )
    if probe.returncode == 0:
        return
    temporary = f"{directory}/.install-{secrets.token_hex(16)}"
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        entry = tarfile.TarInfo(temporary.rsplit("/", 1)[-1])
        entry.mode = mode
        entry.size = len(content)
        # Explicit: a development checkout may belong to a non-root UID.
        entry.uid = entry.gid = 0
        tar.addfile(entry, io.BytesIO(content))
    copied = commands.exact.run_bytes(
        [commands.backend.docker_binary, "cp", "-", f"{current.container_id}:{directory}"],
        timeout=30,
        input_bytes=archive.getvalue(),
    )
    if copied.returncode != 0:
        raise SandboxError(f"could not install the {what}")
    installed = commands.exec_capture(
        spec,
        [
            "/bin/sh",
            "-c",
            'test "$(stat -c %u:%g:%a "$1")" = "0:0:$3" && mv -f "$1" "$2"',
            "sh",
            temporary,
            target,
            f"{mode:o}",
        ],
        workdir="/",
        timeout_s=20,
        user_uid=0,
        user_gid=0,
    )
    if installed.returncode != 0:
        raise SandboxError(f"could not activate the {what}")

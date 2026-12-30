"""Put a downloaded agent CLI version into a retained chat before it runs.

Its files are copied, from the host's own runtime image, to the path an image version
has, ``/opt/runtimes/<runtime>/<version>``. Copied rather than mounted: a retained
chat's state must live in its writable layer (``_verify_mounts``), so the copy
travels with the chat's archive. Activated only if every file is root-owned and
writable by root alone, so no member can change the CLI another member runs.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_exec import install_once
from cloud_agent_host.container.chat_sandbox_models import RuntimeNotDownloaded
from cloud_agent_host.container.runtime_images import discover_or_none, image_id, short_id
from cloud_agent_host.container.sandbox import runtime_bin_dir, runtime_menus
from cloud_agent_host.member_setup.tree_copy import has_root_marker, staged_tree
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.runtime_catalog import downloadable_runtimes

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands

#: Written last, so a copy interrupted half-way is never mistaken for a whole.
MARKER = ".freeinference-runtime"
_COPY_TIMEOUT_S = 300.0

_ACTIVATE = r"""
import os
import stat
import sys

stage, target, version, marker = sys.argv[1:]
source = os.path.join(stage, version)
for root, dirs, files in os.walk(source):
    for name in [root, *(os.path.join(root, entry) for entry in dirs + files)]:
        info = os.lstat(name)
        if info.st_uid != 0 or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022):
            raise RuntimeError(f"runtime file is not protected: {name}")
parent = os.path.dirname(target)
info = os.lstat(parent)
if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
    raise RuntimeError("runtime directory is not protected")
if os.path.lexists(target):
    # A copy that died before its marker: replace it whole.
    import shutil

    shutil.rmtree(target)
os.rename(source, target)
path = os.path.join(target, marker)
with open(path + ".tmp", "w", encoding="utf-8") as handle:
    handle.write(version + "\n")
    handle.flush()
    os.fsync(handle.fileno())
    os.fchmod(handle.fileno(), 0o644)
os.replace(path + ".tmp", path)
"""


def _source_image(commands: SandboxCommands, runtime_id: str, version: str) -> str:
    """An image of this host that holds the version: a build of it, or today's sandbox image.

    Of several builds, the one on today's sandbox image.
    """
    backend = commands.backend
    images = discover_or_none(backend.docker_binary, backend.sandbox_namespace)
    builds = [
        image for image in images or [] if (image.runtime, image.version) == (runtime_id, version)
    ]
    if not builds and version in backend.image_menu().get(runtime_id, []):
        return backend.image
    if images is None:
        raise SandboxError(
            f"could not list this host's downloaded agent versions to find {runtime_id} {version}"
        )
    if not builds:
        raise RuntimeNotDownloaded(
            f"{runtime_id} {version} is not downloaded on this host; "
            "update the agent again from Admin → Agents"
        )
    current = image_id(backend.docker_binary, backend.image)
    for image in builds:
        if current is not None and image.base == short_id(current):
            return image.ref
    return builds[0].ref


def _marker(
    commands: SandboxCommands, spec: ChatSandboxSpec, runtime_id: str, version: str
) -> str | None:
    """Where a chat's copy of ``version`` is marked whole; ``None`` for one it needs no copy of.

    That is for the chat's own container to say, whose image can be older than the host's: the
    version it was made with has no marker, and the host may hold it nowhere else. The container
    that the start proved is held in memory; only one not proven yet is inspected.
    """
    if runtime_id not in downloadable_runtimes():
        return None
    container = commands.exact.proven.get(spec) or commands.exact.require(spec)
    if version in runtime_menus(container.labels).get(runtime_id, []):
        return None
    return f"{runtime_bin_dir(runtime_id, version).removesuffix('/bin')}/{MARKER}"


def ensure_downloaded_runtime_once(
    commands: SandboxCommands, spec: ChatSandboxSpec, runtime_id: str, version: str
) -> None:
    """Do :func:`ensure_downloaded_runtime` under the chat's install lock, once per container.

    No member can change or remove a copy or its marker, so one found holds for
    the container's life.
    """
    marker = _marker(commands, spec, runtime_id, version)
    if marker is not None:
        install_once(
            commands,
            spec,
            marker,
            lambda: _install(commands, spec, runtime_id, version, marker),
        )


def ensure_downloaded_runtime(
    commands: SandboxCommands, spec: ChatSandboxSpec, runtime_id: str, version: str
) -> None:
    """Make ``version`` runnable in this chat; a no-op when it already is."""
    marker = _marker(commands, spec, runtime_id, version)
    if marker is not None:
        _install(commands, spec, runtime_id, version, marker)


def _install(
    commands: SandboxCommands, spec: ChatSandboxSpec, runtime_id: str, version: str, marker: str
) -> None:
    """Copy ``version`` into this chat unless ``marker`` says that a whole copy is there."""
    if has_root_marker(commands, spec, marker, version):
        return
    prefix = marker.removesuffix(f"/{MARKER}")
    stage = f"/opt/runtimes/{runtime_id}/.install-{secrets.token_hex(8)}"
    with staged_tree(
        commands,
        spec,
        image=lambda: _source_image(commands, runtime_id, version),
        source=prefix,
        stage=stage,
        what=f"{runtime_id} {version}",
        copy_timeout_s=_COPY_TIMEOUT_S,
    ):
        activated = commands.exec_capture(
            spec,
            ["/usr/bin/python3", "-I", "-c", _ACTIVATE, stage, prefix, version, MARKER],
            workdir="/",
            timeout_s=120,
            user_uid=0,
            user_gid=0,
        )
        if activated.returncode != 0:
            detail = activated.stderr.decode("utf-8", "replace").strip()[-300:]
            raise SandboxError(f"could not activate {runtime_id} {version} in this chat: {detail}")

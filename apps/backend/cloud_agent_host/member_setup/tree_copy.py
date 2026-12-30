"""Copy a root-owned tree from a trusted image into a retained chat.

Never through the host's own filesystem, whose ownership may differ.
"""

from __future__ import annotations

import subprocess
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, BinaryIO, cast

from cloud_agent_host.container.runtime_images import SOURCE_LABEL
from cloud_agent_shared.errors import SandboxError

#: What Docker says of a copy that found the disk or the sandbox's quota full.
_DISK_FULL = ("no space left on device", "disk quota exceeded")
#: What Docker says of a source that is not in the container.
_NO_SUCH_SOURCE = b"could not find the file"

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands


class DiskFull(SandboxError):
    """A copy found the disk, or the sandbox's share of it, full."""


class CopyTooSlow(SandboxError):
    """A copy did not end in its time."""


def says_disk_full(output: str) -> bool:
    """Whether this output of Docker says that a write found the disk or its quota full."""
    return any(words in output.lower() for words in _DISK_FULL)


def has_root_marker(
    commands: SandboxCommands, spec: ChatSandboxSpec, path: str, content: str
) -> bool:
    """Whether ``path`` in the chat is root's, mode 0644, and holds exactly ``content``."""
    probe = commands.exec_capture(
        spec,
        [
            "/bin/sh",
            "-c",
            'test "$(stat -c %u:%a "$1")" = 0:644 && test "$(cat "$1")" = "$2"',
            "sh",
            path,
            content,
        ],
        workdir="/",
        timeout_s=20,
        user_uid=0,
        user_gid=0,
    )
    return probe.returncode == 0


def copy_tree(
    commands: SandboxCommands,
    *,
    source_id: str,
    source: str,
    target_id: str,
    target: str,
    what: str,
    timeout_s: float,
    may_be_missing: bool = False,
) -> None:
    """Copy ``source`` of one container into the folder ``target`` of another.

    Docker reads and writes both on the host, whether or not they run, and locks each meanwhile. It
    keeps owners, and the whole seconds of files' times; its option ``-a`` would give all files to
    the container's own user. Streamed, not buffered: a CLI is a few hundred megabytes, and a
    workspace can be far larger. With ``may_be_missing``, a ``source`` that does not exist is no
    failure.
    """
    docker = commands.backend.docker_binary
    failure = f"could not copy {what} into this chat"
    try:
        reader = subprocess.Popen(
            [docker, "cp", f"{source_id}:{source}", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise SandboxError(failure) from exc
    said = b""
    try:
        copied = commands.exact.run_bytes(
            [docker, "cp", "-", f"{target_id}:{target}"],
            timeout=timeout_s,
            stdin=cast("BinaryIO", reader.stdout),
        )
    except SandboxError as exc:
        if isinstance(exc.__cause__, subprocess.TimeoutExpired):
            raise CopyTooSlow(f"{failure} in time") from exc
        raise
    finally:
        if reader.stdout is not None:
            reader.stdout.close()
            reader.stdout = None
        try:
            # Docker says one line, which its pipe holds until it is read here.
            _, said = reader.communicate(timeout=30)
            read = reader.returncode
        except subprocess.TimeoutExpired:
            reader.kill()
            reader.communicate()
            read = -1
    if may_be_missing and read != 0 and _NO_SUCH_SOURCE in said.lower():
        return
    if read != 0 or copied.returncode != 0:
        if says_disk_full(copied.stderr.decode("utf-8", "replace")):
            raise DiskFull(f"{failure}: the disk is full")
        raise SandboxError(failure)


@contextmanager
def staged_tree(
    commands: SandboxCommands,
    spec: ChatSandboxSpec,
    *,
    image: Callable[[], str],
    source: str,
    stage: str,
    what: str,
    copy_timeout_s: float,
) -> Iterator[None]:
    """Copy ``source`` out of ``image()`` into the new directory ``stage`` in the chat.

    ``image`` is called only after the chat is found, so a chat that has gone is
    reported as gone. The caller's block activates the tree; ``stage`` and the
    source container are then removed, and a failed removal hides no earlier failure.
    """
    docker = commands.backend.docker_binary
    current = commands.exact.require(spec)
    created = commands.exact.run(
        [
            docker,
            "create",
            "--network",
            "none",
            # Removed later if this process dies before it removes it.
            "--label",
            f"{SOURCE_LABEL}={commands.backend.sandbox_namespace}",
            "--entrypoint",
            "/bin/true",
            image(),
        ],
        timeout=60,
    )
    if created.returncode != 0:
        raise SandboxError(f"could not read {what}")
    source_id = created.stdout.strip()
    try:
        made = commands.exec_capture(
            spec,
            ["mkdir", "-m", "0755", stage],
            workdir="/",
            timeout_s=20,
            user_uid=0,
            user_gid=0,
        )
        if made.returncode != 0:
            raise SandboxError(f"could not prepare {what} in this chat")
        copy_tree(
            commands,
            source_id=source_id,
            source=source,
            target_id=current.container_id,
            target=stage,
            what=what,
            timeout_s=copy_timeout_s,
        )
        yield
    except BaseException:
        with suppress(Exception):
            _remove(commands, spec, stage, source_id)
        raise
    _remove(commands, spec, stage, source_id)


def _remove(commands: SandboxCommands, spec: ChatSandboxSpec, stage: str, source_id: str) -> None:
    """Remove ``stage`` from the chat, then the source container even if that failed."""
    try:
        commands.exec_capture(
            spec, ["rm", "-rf", stage], workdir="/", timeout_s=60, user_uid=0, user_gid=0
        )
    finally:
        commands.exact.run([commands.backend.docker_binary, "rm", source_id], timeout=30)

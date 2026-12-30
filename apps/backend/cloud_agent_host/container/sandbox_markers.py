"""Sandbox-manager-private markers inside one exact retained container.

A marker is a small root-owned file the sandbox user can neither write nor forge. Fixed programs run
as guest root read and write it, with request data only in argv and stdin. Absence is the only soft
outcome: a symlink, a non-regular file, an unexpected owner, mode or link count, an oversized payload
or an identity race fails closed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, NamedTuple, cast, get_args

from cloud_agent_host.container.chat_sandbox_models import CHAT_WORKDIR
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_shared.environment_snapshots import SETUP_MARKER_NAME

if TYPE_CHECKING:
    import subprocess

    from cloud_agent_host.container.chat_sandbox_models import (
        ChatSandboxSpec,
    )
    from cloud_agent_host.container.sandbox_files import SandboxFiles

#: The Sandbox Manager's private directory (0700) of markers (0600), outside every agent-writable
#: or archived root. Retained containers, checkpoints and installation snapshots carry their markers
#: at this path, the only one the manager reads.
MARKER_ROOT = "/var/lib/freeinference-broker"
#: Which installation the container's layer holds.
SETUP_MARKER_MAX_BYTES = 1024
#: While a new chat's workspace is being prepared (``cloud_agent_host.turn.prepared_workspace``).
UNFINISHED_WORKSPACE_MARKER_NAME = "workspace-unfinished-v1"
UNFINISHED_WORKSPACE_MARKER_MAX_BYTES = 64
_UNFINISHED_PAYLOAD = b"being prepared\n"

#: What a first turn finds. ``unfinished`` has the marker; ``finished`` has none and holds files.
FoundWorkspace = Literal["unfinished", "empty", "finished"]

# Shared by every program, so read, publish and delete agree on one trust boundary. The immediate
# parent is checked too because ``O_NOFOLLOW`` protects only the final path component.
_PREAMBLE = r"""
import fcntl
import os
import stat
import sys

root, name, limit_text, uid_text, gid_text = sys.argv[1:6]
limit = int(limit_text)
expected_uid = int(uid_text)
expected_gid = int(gid_text)

IDENTITY = (
    'st_dev', 'st_ino', 'st_mode', 'st_uid', 'st_gid',
    'st_nlink', 'st_size', 'st_mtime_ns', 'st_ctime_ns',
)

def same_identity(left, right):
    return all(getattr(left, field) == getattr(right, field) for field in IDENTITY)

def checked_parent():
    parent = os.path.dirname(root)
    leaf = os.path.basename(root)
    if not parent or not leaf or leaf in ('.', '..'):
        raise RuntimeError('invalid marker root')
    before = os.lstat(parent)
    if (
        not stat.S_ISDIR(before.st_mode)
        or before.st_uid != expected_uid
        or before.st_gid != expected_gid
        or stat.S_IMODE(before.st_mode) & 0o022
    ):
        raise RuntimeError('marker parent cannot be trusted')
    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    after = os.fstat(descriptor)
    if not same_identity(before, after):
        os.close(descriptor)
        raise RuntimeError('marker parent changed while opening')
    return descriptor, leaf

def checked_root():
    parent_fd, leaf = checked_parent()
    try:
        try:
            os.mkdir(leaf, 0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
        else:
            os.fsync(parent_fd)
        before = os.stat(leaf, dir_fd=parent_fd, follow_symlinks=False)
        if (
            not stat.S_ISDIR(before.st_mode)
            or before.st_uid != expected_uid
            or before.st_gid != expected_gid
            or stat.S_IMODE(before.st_mode) != 0o700
        ):
            raise RuntimeError('marker directory cannot be trusted')
        descriptor = os.open(
            leaf,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=parent_fd,
        )
        after = os.fstat(descriptor)
        if not same_identity(before, after):
            os.close(descriptor)
            raise RuntimeError('marker directory changed while opening')
    finally:
        os.close(parent_fd)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    return descriptor

def read_checked(descriptor):
    try:
        before = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_uid != expected_uid
        or before.st_gid != expected_gid
        or stat.S_IMODE(before.st_mode) != 0o600
        or before.st_nlink != 1
        or not 0 < before.st_size <= limit
    ):
        raise RuntimeError('marker file cannot be trusted')
    marker_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=descriptor)
    try:
        opened = os.fstat(marker_fd)
        if not same_identity(before, opened):
            raise RuntimeError('marker file changed while opening')
        chunks = []
        remaining = limit + 1
        while remaining:
            chunk = os.read(marker_fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b''.join(chunks)
        after = os.fstat(marker_fd)
        if not same_identity(opened, after) or len(payload) != before.st_size:
            raise RuntimeError('marker file changed while reading')
        return payload
    finally:
        os.close(marker_fd)
"""

#: Print the marker, or exit with :data:`_ABSENT` when there is none.
_READ_PROGRAM = (
    _PREAMBLE
    + r"""
descriptor = checked_root()
try:
    payload = read_checked(descriptor)
    if payload is None:
        raise SystemExit(44)
    sys.stdout.buffer.write(payload)
finally:
    os.close(descriptor)
"""
)
#: Publish stdin as the marker, atomically and fsynced.
_WRITE_PROGRAM = (
    _PREAMBLE
    + r"""
payload = sys.stdin.buffer.read(limit + 1)
if not 0 < len(payload) <= limit:
    raise RuntimeError('marker payload has an invalid size')
descriptor = checked_root()
temporary = '.%s.%s.tmp' % (name, os.getpid())
try:
    if read_checked(descriptor) == payload:
        raise SystemExit(0)
    marker_fd = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=descriptor,
    )
    try:
        offset = 0
        while offset < len(payload):
            offset += os.write(marker_fd, payload[offset:])
        os.fchmod(marker_fd, 0o600)
        written = os.fstat(marker_fd)
        if (
            written.st_uid != expected_uid
            or written.st_gid != expected_gid
            or stat.S_IMODE(written.st_mode) != 0o600
            or written.st_nlink != 1
            or written.st_size != len(payload)
        ):
            raise RuntimeError('temporary marker cannot be trusted')
        os.fsync(marker_fd)
    finally:
        os.close(marker_fd)
    os.replace(temporary, name, src_dir_fd=descriptor, dst_dir_fd=descriptor)
    os.fsync(descriptor)
    if read_checked(descriptor) != payload:
        raise RuntimeError('published marker failed verification')
finally:
    try:
        os.unlink(temporary, dir_fd=descriptor)
    except FileNotFoundError:
        pass
    os.close(descriptor)
"""
)
#: Remove the marker, if any, durably.
_CLEAR_PROGRAM = (
    _PREAMBLE
    + r"""
descriptor = checked_root()
try:
    if read_checked(descriptor) is None:
        raise SystemExit(0)
    os.unlink(name, dir_fd=descriptor)
    os.fsync(descriptor)
    if read_checked(descriptor) is not None:
        raise RuntimeError('marker deletion was not durable')
finally:
    os.close(descriptor)
"""
)
#: Say what :data:`FoundWorkspace` the directory in the last argument is.
_FOUND_PROGRAM = (
    _PREAMBLE
    + r"""
descriptor = checked_root()
try:
    if read_checked(descriptor) is not None:
        found = 'unfinished'
    else:
        workspace = os.open(sys.argv[6], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            found = 'finished' if os.listdir(workspace) else 'empty'
        finally:
            os.close(workspace)
    sys.stdout.write(found)
finally:
    os.close(descriptor)
"""
)
#: The read program's exit status for a marker that is not there.
_ABSENT = 44


class _Marker(NamedTuple):
    """One marker's file name, size bound and name in errors."""

    name: str
    max_bytes: int
    what: str

    def check(self, payload: object) -> None:
        if not isinstance(payload, bytes) or not 0 < len(payload) <= self.max_bytes:
            raise ValueError(f"{self.what} payload has an invalid size")


_SETUP = _Marker(SETUP_MARKER_NAME, SETUP_MARKER_MAX_BYTES, "environment setup marker")
_UNFINISHED = _Marker(
    UNFINISHED_WORKSPACE_MARKER_NAME,
    UNFINISHED_WORKSPACE_MARKER_MAX_BYTES,
    "unfinished workspace marker",
)


def _stderr_tail(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode("utf-8", "replace")[-300:]


class SandboxMarkers:
    """Read and write a chat container's private markers."""

    def __init__(self, files: SandboxFiles) -> None:
        self.files = files
        self.commands = files.commands
        self.exact = self.commands.exact
        self.backend = self.commands.backend

    def _run_marker_program(
        self,
        spec: ChatSandboxSpec,
        program: str,
        marker: _Marker,
        expected_container_id: str,
        *extra_args: str,
        input_bytes: bytes | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """Run one marker program as guest root in the exact container."""
        return self.commands.exec_capture(
            spec,
            [
                "python3",
                "-I",
                "-c",
                program,
                MARKER_ROOT,
                marker.name,
                str(marker.max_bytes),
                "0",
                "0",
                *extra_args,
            ],
            workdir="/",
            timeout_s=20,
            input_bytes=input_bytes,
            user_uid=0,
            user_gid=0,
            expected_container_id=expected_container_id,
        )

    def _read_marker(
        self, spec: ChatSandboxSpec, marker: _Marker, expected_container_id: str
    ) -> bytes | None:
        """Read one marker from the running container, or ``None`` when it is absent."""
        result = self._run_marker_program(spec, _READ_PROGRAM, marker, expected_container_id)
        if result.returncode == _ABSENT:
            return None
        if result.returncode != 0:
            raise SandboxError(f"{marker.what} cannot be trusted: " + _stderr_tail(result))
        if not 0 < len(result.stdout) <= marker.max_bytes:
            raise SandboxError(f"{marker.what} has an invalid size")
        return result.stdout

    def _write_marker(
        self, spec: ChatSandboxSpec, marker: _Marker, payload: bytes, expected_container_id: str
    ) -> None:
        """Publish one fsynced marker in the running container, in place of an earlier one."""
        marker.check(payload)
        result = self._run_marker_program(
            spec, _WRITE_PROGRAM, marker, expected_container_id, input_bytes=payload
        )
        if result.returncode != 0:
            raise SandboxError(f"{marker.what} could not be persisted: " + _stderr_tail(result))

    def _clear_marker(
        self, spec: ChatSandboxSpec, marker: _Marker, expected_container_id: str
    ) -> None:
        """Remove one marker, if there is one."""
        result = self._run_marker_program(spec, _CLEAR_PROGRAM, marker, expected_container_id)
        if result.returncode != 0:
            raise SandboxError(f"{marker.what} could not be removed: " + _stderr_tail(result))

    def read_environment_setup_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        """Read the "installation done" marker, which checkpoints and snapshots carry along."""
        return self._read_marker(spec, _SETUP, expected_container_id)

    def write_environment_setup_marker(
        self, spec: ChatSandboxSpec, payload: bytes, *, expected_container_id: str
    ) -> None:
        """Record which installation this container's layer holds."""
        self._write_marker(spec, _SETUP, payload, expected_container_id)

    def clear_environment_setup_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> None:
        """Remove the "installation done" marker, if there is one."""
        self._clear_marker(spec, _SETUP, expected_container_id)

    def found_workspace(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> FoundWorkspace:
        """Whether an earlier preparation of the workspace was not finished, or there was none."""
        result = self._run_marker_program(
            spec, _FOUND_PROGRAM, _UNFINISHED, expected_container_id, CHAT_WORKDIR
        )
        found = result.stdout.decode("utf-8", "replace")
        if result.returncode != 0 or found not in get_args(FoundWorkspace):
            raise SandboxError(f"{_UNFINISHED.what} cannot be trusted: " + _stderr_tail(result))
        return cast("FoundWorkspace", found)

    def mark_workspace_unfinished(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> None:
        """Record that the workspace is being prepared."""
        self._write_marker(spec, _UNFINISHED, _UNFINISHED_PAYLOAD, expected_container_id)

    def mark_workspace_finished(self, spec: ChatSandboxSpec, *, expected_container_id: str) -> None:
        """Record that every file of the workspace is in place."""
        self._clear_marker(spec, _UNFINISHED, expected_container_id)

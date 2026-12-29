"""Sandbox-manager-private markers inside one exact retained container.

A marker is a small root-owned file the sandbox user can neither write nor forge. In a running
container, fixed programs run as guest root read and write it, with request data only in argv and
stdin. The final marker is copied through ``docker cp`` in a stopped container, and in a running one
that can start no program, such as a sandbox at its limit of processes. Absence is the only soft
outcome: a symlink, a non-regular file, an unexpected owner, mode or link count, an oversized payload
or an identity race fails closed.
"""

from __future__ import annotations

import io
import tarfile
import tempfile
from typing import TYPE_CHECKING, NamedTuple

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_shared.environment_snapshots import SETUP_MARKER_NAME

if TYPE_CHECKING:
    import subprocess

    from cloud_agent_host.container.chat_sandbox_models import (
        ChatSandboxInspection,
        ChatSandboxSpec,
    )
    from cloud_agent_host.container.sandbox_files import SandboxFiles

#: The Sandbox Manager's private directory (0700) of markers (0600), outside every agent-writable
#: or archived root. Retained containers, checkpoints and installation snapshots carry their markers
#: at this path, the only one the manager reads.
INITIAL_ARCHIVE_MARKER_ROOT = "/var/lib/freeinference-broker"
#: Receipt of the immutable pre-prompt archive.
INITIAL_ARCHIVE_MARKER_NAME = "initial-archive-v1.json"
INITIAL_ARCHIVE_MARKER_MAX_BYTES = 4096
#: Policy fence written before a final Docker stop. A newer running lifecycle replaces it: the
#: retained bridge, not the marker's presence, tells pending from completed final archival.
FINAL_ARCHIVE_MARKER_NAME = "final-archive-v1.json"
FINAL_ARCHIVE_MARKER_PATH = f"{INITIAL_ARCHIVE_MARKER_ROOT}/{FINAL_ARCHIVE_MARKER_NAME}"
# The uploaded receipt can exceed 4 KiB at the policy's and S3 VersionId's field bounds.
FINAL_ARCHIVE_MARKER_MAX_BYTES = 8192
#: Which installation the container's layer holds.
SETUP_MARKER_MAX_BYTES = 1024
#: A new chat's workspace, prepared by a turn that ended before its prompt reached the CLI, for the
#: next turn to start from (``cloud_agent_host.turn.prepared_workspace``).
PREPARED_WORKSPACE_MARKER_NAME = "prepared-workspace-v1.json"
PREPARED_WORKSPACE_MARKER_MAX_BYTES = 2048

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
#: Publish stdin as the marker, atomically and fsynced. ``argv[6]`` says
#: whether a different marker already there may be replaced.
_WRITE_PROGRAM = (
    _PREAMBLE
    + r"""
payload = sys.stdin.buffer.read(limit + 1)
if not 0 < len(payload) <= limit:
    raise RuntimeError('marker payload has an invalid size')
replace_existing = sys.argv[6] == '1'
descriptor = checked_root()
temporary = '.%s.%s.tmp' % (name, os.getpid())
try:
    existing = read_checked(descriptor)
    if existing is not None:
        if existing == payload:
            raise SystemExit(0)
        if not replace_existing:
            raise RuntimeError('a different marker already exists')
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
#: Remove the marker only if it is still the one given on stdin.
_DELETE_PROGRAM = (
    _PREAMBLE
    + r"""
expected = sys.stdin.buffer.read(limit + 1)
if not 0 < len(expected) <= limit:
    raise RuntimeError('expected marker has an invalid size')
descriptor = checked_root()
try:
    if read_checked(descriptor) != expected:
        raise RuntimeError('marker changed before deletion')
    os.unlink(name, dir_fd=descriptor)
    os.fsync(descriptor)
    try:
        os.stat(name, dir_fd=descriptor, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        raise RuntimeError('marker deletion was not durable')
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


_INITIAL = _Marker(
    INITIAL_ARCHIVE_MARKER_NAME, INITIAL_ARCHIVE_MARKER_MAX_BYTES, "initial archive marker"
)
_FINAL = _Marker(FINAL_ARCHIVE_MARKER_NAME, FINAL_ARCHIVE_MARKER_MAX_BYTES, "final archive marker")
_SETUP = _Marker(SETUP_MARKER_NAME, SETUP_MARKER_MAX_BYTES, "environment setup marker")
_PREPARED = _Marker(
    PREPARED_WORKSPACE_MARKER_NAME, PREPARED_WORKSPACE_MARKER_MAX_BYTES, "prepared workspace marker"
)


def _stderr_tail(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode("utf-8", "replace")[-300:]


def _never_ran(result: subprocess.CompletedProcess[bytes]) -> bool:
    """Whether Docker could not start a marker program, or it was killed. None exits like this."""
    return result.returncode > 125


class SandboxMarkers:
    """Read and write a chat container's private markers."""

    def __init__(self, files: SandboxFiles) -> None:
        self.files = files
        self.commands = files.commands
        self.exact = self.commands.exact
        self.backend = self.commands.backend

    def _require_marker_container(
        self, spec: ChatSandboxSpec, expected_container_id: str, *, running: bool
    ) -> ChatSandboxInspection:
        """The container ``spec`` names, if it is the expected one, running or stopped as required.

        A different container means the sandbox was lost, not that it is busy.
        """
        current = self.exact.require(spec)
        if current.container_id != expected_container_id:
            raise RetainedChatLost("chat sandbox container identity changed before marker access")
        if current.running != running:
            state = "running" if running else "stopped"
            raise SandboxError(f"final archive marker requires the exact {state} container")
        return current

    def _run_marker_program(
        self,
        spec: ChatSandboxSpec,
        program: str,
        marker: _Marker,
        expected_container_id: str,
        *extra_args: str,
        input_bytes: bytes | None = None,
        headroom: bool = True,
    ) -> subprocess.CompletedProcess[bytes]:
        """Run one marker program as guest root in the exact container."""
        return self.commands.exec_capture(
            spec,
            [
                "python3",
                "-I",
                "-c",
                program,
                INITIAL_ARCHIVE_MARKER_ROOT,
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
            headroom=headroom,
        )

    def _read_marker(
        self, spec: ChatSandboxSpec, marker: _Marker, expected_container_id: str
    ) -> bytes | None:
        """Read one marker from the running container, or ``None`` when it is absent."""
        return self._read_result(
            marker, self._run_marker_program(spec, _READ_PROGRAM, marker, expected_container_id)
        )

    @staticmethod
    def _read_result(marker: _Marker, result: subprocess.CompletedProcess[bytes]) -> bytes | None:
        if result.returncode == _ABSENT:
            return None
        if result.returncode != 0:
            raise SandboxError(f"{marker.what} cannot be trusted: " + _stderr_tail(result))
        if not 0 < len(result.stdout) <= marker.max_bytes:
            raise SandboxError(f"{marker.what} has an invalid size")
        return result.stdout

    def _write_marker(
        self,
        spec: ChatSandboxSpec,
        marker: _Marker,
        payload: bytes,
        expected_container_id: str,
        *,
        replace_existing: bool,
    ) -> None:
        """Publish one fsynced marker in the running container."""
        marker.check(payload)
        result = self._run_marker_program(
            spec,
            _WRITE_PROGRAM,
            marker,
            expected_container_id,
            "1" if replace_existing else "0",
            input_bytes=payload,
        )
        self._require_written(marker, result)

    @staticmethod
    def _require_written(marker: _Marker, result: subprocess.CompletedProcess[bytes]) -> None:
        if result.returncode != 0:
            raise SandboxError(f"{marker.what} could not be persisted: " + _stderr_tail(result))

    def _delete_marker(
        self,
        spec: ChatSandboxSpec,
        marker: _Marker,
        expected_payload: bytes,
        expected_container_id: str,
    ) -> None:
        """Remove one marker, only if it still holds ``expected_payload``."""
        marker.check(expected_payload)
        result = self._run_marker_program(
            spec, _DELETE_PROGRAM, marker, expected_container_id, input_bytes=expected_payload
        )
        if result.returncode != 0:
            raise SandboxError(
                f"{marker.what} could not be removed safely: " + _stderr_tail(result)
            )

    def read_initial_archive_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        """Read the initial archive's receipt."""
        return self._read_marker(spec, _INITIAL, expected_container_id)

    def write_initial_archive_marker(
        self, spec: ChatSandboxSpec, payload: bytes, *, expected_container_id: str
    ) -> None:
        """Publish the initial archive's receipt, never over a different one.

        That one may describe an object whose commit response was lost: it is the only safe retry
        proof.
        """
        self._write_marker(spec, _INITIAL, payload, expected_container_id, replace_existing=False)

    def delete_initial_archive_marker(
        self, spec: ChatSandboxSpec, expected_payload: bytes, *, expected_container_id: str
    ) -> None:
        """Remove the initial archive's receipt, only if it is still the one read."""
        self._delete_marker(spec, _INITIAL, expected_payload, expected_container_id)

    def read_environment_setup_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        """Read the "installation done" marker, which checkpoints and snapshots carry along."""
        return self._read_marker(spec, _SETUP, expected_container_id)

    def write_environment_setup_marker(
        self, spec: ChatSandboxSpec, payload: bytes, *, expected_container_id: str
    ) -> None:
        """Record which installation this container's layer holds."""
        self._write_marker(spec, _SETUP, payload, expected_container_id, replace_existing=True)

    def clear_environment_setup_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> None:
        """Remove the "installation done" marker, if there is one."""
        result = self._run_marker_program(spec, _CLEAR_PROGRAM, _SETUP, expected_container_id)
        if result.returncode != 0:
            raise SandboxError(f"{_SETUP.what} could not be removed: " + _stderr_tail(result))

    def read_prepared_workspace_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        """Read the record of a new chat's workspace kept for its next turn."""
        return self._read_marker(spec, _PREPARED, expected_container_id)

    def write_prepared_workspace_marker(
        self, spec: ChatSandboxSpec, payload: bytes, *, expected_container_id: str
    ) -> None:
        """Record the prepared workspace a turn leaves for the chat's next one."""
        self._write_marker(spec, _PREPARED, payload, expected_container_id, replace_existing=True)

    def delete_prepared_workspace_marker(
        self, spec: ChatSandboxSpec, expected_payload: bytes, *, expected_container_id: str
    ) -> None:
        """Remove the prepared workspace record, only if it is still the one read."""
        self._delete_marker(spec, _PREPARED, expected_payload, expected_container_id)

    def write_final_archive_marker(
        self, spec: ChatSandboxSpec, payload: bytes, *, expected_container_id: str
    ) -> None:
        """Fence a running container's pending final archive to one immutable policy.

        Replaces the marker a completed earlier stop may have left in the writable layer.
        """
        _FINAL.check(payload)
        self._require_marker_container(spec, expected_container_id, running=True)
        result = self._run_marker_program(
            spec,
            _WRITE_PROGRAM,
            _FINAL,
            expected_container_id,
            "1",
            input_bytes=payload,
            headroom=False,
        )
        if _never_ran(result):
            self._copy_final_marker_in(spec, payload, expected_container_id, running=True)
            return
        self._require_written(_FINAL, result)

    def read_running_final_archive_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        """Read a running container's final marker."""
        self._require_marker_container(spec, expected_container_id, running=True)
        result = self._run_marker_program(
            spec, _READ_PROGRAM, _FINAL, expected_container_id, headroom=False
        )
        if _never_ran(result):
            return self._copy_final_marker_out_optional(spec, expected_container_id, running=True)
        return self._read_result(_FINAL, result)

    def clear_final_archive_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> None:
        """Remove the final marker, if any, from a running container."""
        self._require_marker_container(spec, expected_container_id, running=True)
        result = self._run_marker_program(spec, _CLEAR_PROGRAM, _FINAL, expected_container_id)
        if result.returncode != 0:
            raise SandboxError(
                "final archive marker could not be cleared safely: " + _stderr_tail(result)
            )

    def read_final_archive_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes:
        """Copy the final marker out of a stopped container, checking its tar entry first."""
        return self._copy_final_marker_out(spec, expected_container_id, running=False)

    def _copy_final_marker_out(
        self, spec: ChatSandboxSpec, expected_container_id: str, *, running: bool
    ) -> bytes:
        self._require_marker_container(spec, expected_container_id, running=running)
        with tempfile.TemporaryFile(prefix="cloud-agent-final-archive-marker-") as archive:
            self.files.export_archive(
                spec,
                FINAL_ARCHIVE_MARKER_PATH,
                archive,
                max_bytes=FINAL_ARCHIVE_MARKER_MAX_BYTES + 32 * 1024,
                expected_container_id=expected_container_id,
            )
            archive.seek(0)
            try:
                with tarfile.open(fileobj=archive, mode="r:*") as copied:
                    entries = copied.getmembers()
                    if len(entries) != 1:
                        raise SandboxError("final archive marker copy has unexpected entries")
                    entry = entries[0]
                    if (
                        not entry.isreg()
                        or entry.name.rsplit("/", 1)[-1] != FINAL_ARCHIVE_MARKER_NAME
                        or entry.uid != 0
                        or entry.gid != 0
                        or entry.mode & 0o7777 != 0o600
                        or not 0 < entry.size <= FINAL_ARCHIVE_MARKER_MAX_BYTES
                    ):
                        raise SandboxError("final archive marker cannot be trusted")
                    source = copied.extractfile(entry)
                    if source is None:
                        raise SandboxError("final archive marker has no readable payload")
                    payload = source.read(FINAL_ARCHIVE_MARKER_MAX_BYTES + 1)
            except (tarfile.TarError, OSError) as exc:
                raise SandboxError("final archive marker copy is invalid") from exc
        if len(payload) != entry.size:
            raise SandboxError("final archive marker changed while being read")
        return payload

    def read_stopped_final_archive_marker_optional(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        """Read a stopped container's final marker, or ``None`` when Docker finds no such file."""
        return self._copy_final_marker_out_optional(spec, expected_container_id, running=False)

    def _copy_final_marker_out_optional(
        self, spec: ChatSandboxSpec, expected_container_id: str, *, running: bool
    ) -> bytes | None:
        try:
            return self._copy_final_marker_out(spec, expected_container_id, running=running)
        except FileNotFoundError as exc:
            # export_archive raises exactly this for the missing source path; a file missing on the
            # host is another failure, and must still prevent activation.
            if exc.args != (FINAL_ARCHIVE_MARKER_PATH,):
                raise
            return None

    def write_stopped_final_archive_marker(
        self, spec: ChatSandboxSpec, payload: bytes, *, expected_container_id: str
    ) -> None:
        """Copy the final marker into a stopped container's layer, then read it back.

        A partial copy leaves an invalid marker and so fails closed.
        """
        _FINAL.check(payload)
        self._copy_final_marker_in(spec, payload, expected_container_id, running=False)

    def _copy_final_marker_in(
        self, spec: ChatSandboxSpec, payload: bytes, expected_container_id: str, *, running: bool
    ) -> None:
        current = self._require_marker_container(spec, expected_container_id, running=running)
        parent, _, directory_name = INITIAL_ARCHIVE_MARKER_ROOT.rpartition("/")
        with tempfile.TemporaryFile(prefix="cloud-agent-final-archive-marker-write-") as archive:
            with tarfile.open(fileobj=archive, mode="w") as payload_archive:
                # TarInfo's defaults are uid, gid and mtime 0.
                directory = tarfile.TarInfo(directory_name)
                directory.type = tarfile.DIRTYPE
                directory.mode = 0o700
                payload_archive.addfile(directory)
                entry = tarfile.TarInfo(f"{directory_name}/{FINAL_ARCHIVE_MARKER_NAME}")
                entry.size = len(payload)
                entry.mode = 0o600
                payload_archive.addfile(entry, io.BytesIO(payload))
            archive.seek(0)
            result = self.exact.run_bytes(
                [self.backend.docker_binary, "cp", "-", f"{current.container_id}:{parent}"],
                timeout=30,
                stdin=archive,
            )
        if result.returncode != 0:
            raise SandboxError(
                "copied final archive marker could not be persisted: " + _stderr_tail(result)
            )
        if payload != self._copy_final_marker_out(spec, expected_container_id, running=running):
            raise SandboxError("copied final archive marker failed verification")

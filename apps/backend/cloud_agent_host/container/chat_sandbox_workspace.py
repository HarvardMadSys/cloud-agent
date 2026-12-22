"""The shared workspace and private member homes inside a retained chat container."""

from __future__ import annotations

import contextlib
import os
import re
import selectors
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_members import MemberExecMixin
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    CHAT_STATE_DIR,
    CHAT_WORKDIR,
    CLAUDE_SHARED_PROJECTS_DIR,
    MEMBER_UID_BASE,
    ArchiveExportTooLarge,
    ChatSandboxSpec,
    RetainedChatLost,
)
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from typing import IO, BinaryIO

    from _typeshed import SupportsWrite


#: ``docker cp`` time allowed per GiB, and the floor for a smaller archive. The floor also bounds a
#: Docker daemon that accepts an export but never produces its first tar header.
ARCHIVE_TIMEOUT_PER_GIB_S = 120.0
#: Where Codex, OpenCode and Kilo keep one mode-0700 provider home per member
#: (``member_homes.PRIVATE_MEMBER_STATE_ROOTS``); see
#: :meth:`WorkspaceFilesMixin.ensure_private_member_collections`.
PRIVATE_MEMBER_HOME_COLLECTIONS = tuple(
    f"{CHAT_STATE_DIR}/{runtime}-homes" for runtime in ("codex", "opencode", "kilo")
)
#: A directory of another UID's that this user cannot search is skipped: an installation snapshot
#: holds the installer's files, and ``mkdir -m 700`` in one member's turn must not fail every other
#: member's. Not in Claude's shared ``projects/``, whose directories are history a later resume
#: reads.
_NOT_OURS_AND_UNSEARCHABLE = '\\( -type d ! -uid "$me" ! \\( -readable -executable \\) -prune \\)'
#: Opens a directory (rwx and setgid) or a file (rw) to the group in one walk. An entry that already
#: has its bits is left alone: no chmod, and no new ctime for Git's index to re-check. One group,
#: because ``find`` binds an implicit AND tighter than ``-o`` and a ``-uid`` before it must apply to
#: both branches.
_OPEN_TO_GROUP = (
    "\\( \\( -type d ! -perm -2070 -exec chmod g+rwx,g+s -- {} + \\) "
    "-o \\( -type f ! -perm -0060 -exec chmod g+rw -- {} + \\) \\)"
)
SHARED_WORKSPACE_PERMISSIONS_SCRIPT = (
    "set -eu; me=$(id -u); "
    f"find {CHAT_WORKDIR} {CHAT_STATE_DIR} -xdev {_NOT_OURS_AND_UNSEARCHABLE} "
    f'-o -uid "$me" {_OPEN_TO_GROUP}; '
    f"git -C {CHAT_WORKDIR} config core.sharedRepository group"
)
_FULL_OBJECT_ID = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")


def _pump_archive_export(
    process: subprocess.Popen[bytes],
    stdout: IO[bytes],
    destination: SupportsWrite[bytes],
    *,
    export_deadline: float,
    max_bytes: int,
    path: str,
) -> int:
    """Copy ``docker cp``'s output to ``destination`` until it ends; return the bytes copied."""
    total = 0
    with selectors.DefaultSelector() as selector:
        selector.register(stdout, selectors.EVENT_READ)
        while True:
            remaining = export_deadline - time.monotonic()
            if remaining <= 0:
                raise SandboxError("chat sandbox archive export timed out")
            if not selector.select(timeout=min(remaining, 1.0)) and process.poll() is None:
                continue
            chunk = os.read(stdout.fileno(), 1024 * 1024)
            if not chunk:
                return total
            total += len(chunk)
            if total > max_bytes:
                raise ArchiveExportTooLarge(
                    f"chat sandbox archive for {path!r} exceeds its byte limit"
                )
            if destination.write(chunk) != len(chunk):
                raise SandboxError("chat sandbox archive destination accepted a short write")


class WorkspaceFilesMixin(MemberExecMixin):
    """Keep the shared workspace and member homes, and copy trees in and out; part of ``ChatSandboxManager``."""

    def prepare_shared_workspace(self, spec: ChatSandboxSpec) -> None:
        """Make the imported owner tree writable through the shared group."""
        result = self.exec_capture(
            spec,
            ["/bin/sh", "-c", SHARED_WORKSPACE_PERMISSIONS_SCRIPT],
            workdir="/",
            timeout_s=120,
        )
        if result.returncode != 0:
            raise SandboxError(
                "shared workspace permission preparation failed: "
                + result.stderr.decode("utf-8", "replace")[:300]
            )

    def ensure_private_member_collections(self, spec: ChatSandboxSpec) -> None:
        """Make every provider-home collection one no member can rename or swap.

        A home's mode 0700 does not stop a sibling from renaming it out of a group-writable
        directory and putting its own tree at the known path. So /agent-state is made sticky, and
        each collection is owned by the sandbox user, which is no member's UID, with mode 3770. An
        entry at a collection's name that the sandbox user does not own (a sibling's squat, or a
        symlink) is moved aside, which the owner of a sticky directory may always do.
        """
        script = (
            'set -eu; me=$(id -u); group=$(id -g); root="$1"; shift; '
            'test -n "$(find "$root" -maxdepth 0 -type d -uid "$me")" '
            '|| { echo "shared state root is not owned by the sandbox user" >&2; exit 1; }; '
            'chmod +t -- "$root"; '
            'for collection in "$@"; do '
            "attempt=0; "
            'until mkdir -m 3770 -- "$collection" 2>/dev/null '
            '|| test -n "$(find "$collection" -maxdepth 0 -type d -uid "$me" -gid "$group")"; '
            "do "
            'attempt=$((attempt + 1)); test "$attempt" -le 3; '
            'mv -T -- "$collection" "$collection.refused-$$-$attempt"; '
            "done; "
            'chmod 3770 -- "$collection"; '
            "done"
        )
        result = self.exec_capture(
            spec,
            ["/bin/sh", "-c", script, "sh", CHAT_STATE_DIR, *PRIVATE_MEMBER_HOME_COLLECTIONS],
            workdir="/",
            timeout_s=60,
        )
        if result.returncode != 0:
            raise SandboxError(
                "private member home collections could not be secured: "
                + result.stderr.decode("utf-8", "replace")[:300]
            )

    def normalize_member_files(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
        user_gid: int,
    ) -> None:
        """Expose one member's credential-free workspace/state writes to peers."""
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        # Private homes are never widened, not even by their owner: their config and plugins run
        # with that member's credentials at every process start. Of /agent-state/claude only
        # projects/ is shared, so only it is opened, and without the prune for unsearchable
        # directories: one there is history that the next member's resume would miss without a word,
        # so the pass fails instead. What find and chmod print is thrown away, since a hostile tree
        # makes them print without bound; a failed walk is named by the script itself.
        trusted_prunes = "".join(f"-o -path {path} " for path in PRIVATE_MEMBER_HOME_COLLECTIONS)
        script = (
            "set -eu; me=$1; "
            'failed() { echo "files under $1 could not be opened to the group" >&2; exit 1; }; '
            f'normalize() {{ find "$1" -xdev -uid "$me" {_OPEN_TO_GROUP} 2>/dev/null '
            '|| failed "$1"; }; '
            f"find {CHAT_WORKDIR} -xdev {_NOT_OURS_AND_UNSEARCHABLE} "
            f'-o -uid "$me" {_OPEN_TO_GROUP} 2>/dev/null || failed {CHAT_WORKDIR}; '
            f"find {CHAT_STATE_DIR} -xdev "
            f"\\( -path {CHAT_STATE_DIR}/.platform "
            f"-o -path {CHAT_STATE_DIR}/claude "
            f"{trusted_prunes}\\) -prune -o {_NOT_OURS_AND_UNSEARCHABLE} "
            f'-o -uid "$me" {_OPEN_TO_GROUP} 2>/dev/null || failed {CHAT_STATE_DIR}; '
            f"if test -d {CLAUDE_SHARED_PROJECTS_DIR}; then "
            f"normalize {CLAUDE_SHARED_PROJECTS_DIR}; fi"
        )
        result = self.exec_capture(
            spec,
            ["/bin/sh", "-c", script, "sh", str(user_uid)],
            workdir="/",
            timeout_s=120,
            user_uid=user_uid,
            user_gid=user_gid,
        )
        if result.returncode != 0:
            raise SandboxError(
                "shared member permission normalization failed: "
                + result.stderr[-300:].decode("utf-8", "replace")
            )

    def reset_unsettled_state(self, spec: ChatSandboxSpec, *, keep_workspace: bool = False) -> None:
        """Clear a never-settled first-turn import before an idempotent retry.

        Only for checkout or setup failures before the Agent CLI saw the user's message; a failed
        prompt admission is marked LOST and never gets here. ``keep_workspace`` leaves
        ``/workspace`` alone where it holds an installation snapshot, or the tree that an unadmitted
        first turn prepared for this one (``cloud_agent_host.turn.prepared_workspace``).

        Only a member's own UID can open its private home, so the reset first has each owner remove
        its homes, and only then clears the roots.
        """
        collections = " ".join(PRIVATE_MEMBER_HOME_COLLECTIONS)
        script = (
            "set -eu; "
            f"owners=$(for collection in {collections}; do "
            'test -d "$collection" || continue; '
            'find "$collection" -mindepth 1 -maxdepth 1 ! -uid "$(id -u)" -printf "%U\\n"; '
            "done | sort -u); "
            'if test -n "$owners"; then printf "%s\\n" "$owners"; exit 75; fi; '
            f"for root in {CHAT_STATE_DIR if keep_workspace else f'{CHAT_WORKDIR} {CHAT_STATE_DIR}'}; do "
            'find "$root" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +; '
            "done"
        )
        for attempt in range(2):
            result = self.exec_capture(
                spec,
                ["/bin/sh", "-c", script],
                workdir="/",
                timeout_s=120,
            )
            if result.returncode != 75 or attempt:
                break
            self._clear_private_member_homes(spec, result.stdout)
        if result.returncode != 0:
            raise SandboxError(
                "chat sandbox unsettled-state reset failed: "
                + result.stderr.decode("utf-8", "replace")[:300]
            )

    def _clear_private_member_homes(self, spec: ChatSandboxSpec, owners: bytes) -> None:
        """Have each named member UID remove the provider homes it owns."""
        uids: set[int] = set()
        for line in owners.decode("ascii", "replace").split():
            if not line.isdigit():
                raise SandboxError("private member home owners are malformed")
            uid = int(line)
            if not MEMBER_UID_BASE <= uid < MEMBER_UID_BASE + spec.resident_slot_capacity:
                raise SandboxError(f"private member home is owned by unexpected uid {uid}")
            uids.add(uid)
        collections = " ".join(PRIVATE_MEMBER_HOME_COLLECTIONS)
        script = (
            "set -eu; uid=$(id -u); "
            f"for collection in {collections}; do "
            'test -d "$collection" || continue; '
            'find "$collection" -mindepth 1 -maxdepth 1 -uid "$uid" -exec rm -rf -- {} +; '
            "done"
        )
        for uid in sorted(uids):
            result = self.exec_capture(
                spec,
                ["/bin/sh", "-c", script],
                workdir="/",
                timeout_s=120,
                user_uid=uid,
                user_gid=self.backend.gid,
            )
            if result.returncode != 0:
                raise SandboxError(
                    "private member home could not be cleared: "
                    + result.stderr.decode("utf-8", "replace")[:300]
                )

    def import_base_bundle(
        self,
        spec: ChatSandboxSpec,
        bundle: BinaryIO,
        *,
        commit: str,
        env: dict[str, str] | None = None,
    ) -> None:
        """Import a follow-up's base objects without changing workspace Git state.

        ``git bundle unbundle`` adds objects only: HEAD, refs, the index and files stay.
        """
        if bundle.seek(0, os.SEEK_END) == 0:
            raise ValueError("base bundle must be non-empty")
        bundle.seek(0)
        if not _FULL_OBJECT_ID.fullmatch(commit):
            raise ValueError("base bundle commit must be a full Git object id")
        script = (
            'set -eu; expected="$1"; object="$2"; '
            f"bundle={ACTIVATION_TMPFS}/base.bundle; "
            "umask 077; trap 'rm -f \"$bundle\"' EXIT HUP INT TERM; "
            'cat > "$bundle"; '
            'set -- $(git bundle list-heads "$bundle" HEAD); '
            'test "$#" -eq 2; test "$1" = "$expected"; test "$2" = HEAD; '
            'git bundle verify "$bundle" >/dev/null; '
            'git bundle unbundle "$bundle" >/dev/null; '
            'git cat-file -e "$object"'
        )
        # A partial clone fetches a missing prerequisite through a transport the workspace's own
        # config names (``remote.*.uploadpack``, ``core.sshCommand``). An empty
        # ``GIT_ALLOW_PROTOCOL`` allows none, whatever ``protocol.*.allow`` says.
        result = self.exec_capture(
            spec,
            ["/bin/sh", "-c", script, "sh", commit, f"{commit}^{{commit}}"],
            env={**(env or {}), "GIT_ALLOW_PROTOCOL": ""},
            workdir=CHAT_WORKDIR,
            timeout_s=300,
            stdin=bundle,
        )
        bundle.seek(0)
        if result.returncode != 0:
            raise SandboxError(
                "retained base bundle import failed: "
                + result.stderr.decode("utf-8", "replace")[-300:]
            )

    def import_archive(self, spec: ChatSandboxSpec, path: str, archive: bytes | BinaryIO) -> None:
        """Write a validated tar, or a real file positioned at its start, through ``docker cp``.

        A file becomes the command's standard input, so a large checkout is never read into this
        process.
        """
        self.exact.require(spec)
        self._validate_container_path(path)
        if isinstance(archive, bytes):
            size, input_bytes, stdin = len(archive), archive, None
        else:
            size = os.fstat(archive.fileno()).st_size - archive.tell()
            input_bytes, stdin = None, archive
        result = self.exact.run_bytes(
            [self.backend.docker_binary, "cp", "-", f"{spec.container_name}:{path}"],
            timeout=ARCHIVE_TIMEOUT_PER_GIB_S * max(1.0, size / (1 << 30)),
            input_bytes=input_bytes,
            stdin=stdin,
        )
        if result.returncode != 0:
            raise SandboxError(
                "chat sandbox archive import failed: "
                + result.stderr.decode("utf-8", "replace")[:300]
            )

    def export_archive(
        self,
        spec: ChatSandboxSpec,
        path: str,
        destination: SupportsWrite[bytes],
        *,
        max_bytes: int,
        expected_container_id: str | None = None,
        deadline: float | None = None,
    ) -> int:
        """Stream one container-owned path as Docker's tar archive; return its size.

        Works on running and stopped containers, by the inspected container id rather than its
        reusable name. Callers own the lifecycle barrier that makes the point in time consistent.
        """
        if max_bytes <= 0:
            raise ValueError("chat sandbox archive export limit must be positive")
        current = self.exact.require(spec)
        if expected_container_id and current.container_id != expected_container_id:
            raise RetainedChatLost("chat sandbox container identity changed during archive export")
        self._validate_container_path(path)
        command = [self.backend.docker_binary, "cp", f"{current.container_id}:{path}", "-"]
        export_deadline = time.monotonic() + ARCHIVE_TIMEOUT_PER_GIB_S * max(
            1.0, max_bytes / (1 << 30)
        )
        if deadline is not None:
            export_deadline = min(export_deadline, deadline)
        if export_deadline <= time.monotonic():
            raise SandboxError("chat sandbox archive export timed out")
        with tempfile.TemporaryFile(prefix="cloud-agent-docker-cp-error-") as stderr:
            try:
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=stderr)
            except OSError as exc:
                raise SandboxError(f"chat sandbox archive export failed: {exc}") from exc
            assert process.stdout is not None
            try:
                total = _pump_archive_export(
                    process,
                    process.stdout,
                    destination,
                    export_deadline=export_deadline,
                    max_bytes=max_bytes,
                    path=path,
                )
                try:
                    returncode = process.wait(timeout=max(0.0, export_deadline - time.monotonic()))
                except subprocess.TimeoutExpired as exc:
                    raise SandboxError("chat sandbox archive export timed out") from exc
            except BaseException:
                process.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=5)
                raise
            finally:
                process.stdout.close()
            if returncode != 0:
                stderr.seek(0)
                detail = stderr.read(4096).decode("utf-8", "replace").strip()
                missing = f"Could not find the file {path} in container {current.container_id}"
                if total == 0 and detail in {missing, f"Error response from daemon: {missing}"}:
                    raise FileNotFoundError(path)
                raise SandboxError(
                    "chat sandbox archive export failed: " + (detail[:300] or "Docker cp failed")
                )
        return total

    @staticmethod
    def _validate_container_path(path: str) -> None:
        if not path.startswith("/") or "\x00" in path:
            raise ValueError("container archive path must be absolute")

"""The shared workspace and private member homes inside a retained chat container."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import logging
import os
import posixpath
import re
import selectors
import shlex
import subprocess
import tarfile
import tempfile
import time
from typing import TYPE_CHECKING, Final

from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    CHAT_STATE_DIR,
    CHAT_UPLOADS_DIR,
    CHAT_WORKDIR,
    CLAUDE_SHARED_PROJECTS_DIR,
    MEMBER_UID_BASE,
    ArchiveExportTooLarge,
    ChatSandboxSpec,
    RetainedChatLost,
    validate_member_identity,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_shared.git.branches import branch_name_for
from cloud_agent_shared.git.source_archive import MAX_UPLOAD_NAME_BYTES, upload_name_too_long
from cloud_agent_shared.git.temporary_workspace import (
    TEMPORARY_WORKSPACE_BASE_SHA,
    TEMPORARY_WORKSPACE_BRANCH,
    TEMPORARY_WORKSPACE_IGNORES,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import IO, Any, BinaryIO

    from _typeshed import SupportsWrite

    from cloud_agent_host.container.sandbox_commands import SandboxCommands

logger = logging.getLogger("cloud_agent_host.chat_sandbox")

#: ``docker cp`` time allowed per GiB, and the floor for a smaller archive. The floor also bounds a
#: Docker daemon that accepts an export but never produces its first tar header.
ARCHIVE_TIMEOUT_PER_GIB_S = 120.0
#: Where Codex, OpenCode and Kilo keep one mode-0700 provider home per member
#: (``member_homes.PRIVATE_MEMBER_STATE_ROOTS``); see
#: :meth:`SandboxFiles.ensure_private_member_collections`.
PRIVATE_MEMBER_HOME_COLLECTIONS = tuple(
    f"{CHAT_STATE_DIR}/{runtime}-homes" for runtime in ("codex", "opencode", "kilo")
)
#: Opens trees to the group: rwx and setgid on a directory, rw on a file, of what this user owns.
#:
#: Members share these trees, so a sibling can replace any entry with a symlink at any moment, and a
#: ``chmod`` by path would follow it, out to the member's own private directories. So every
#: directory is reached from its parent's descriptor, and an entry is pinned with
#: ``O_PATH | O_NOFOLLOW``, checked on that descriptor and changed through it. ``fchmod`` refuses
#: such a descriptor, hence ``/proc/self/fd``.
#:
#: ``argv``: the member's UID, and a JSON list of walks. Each has a ``root``; ``skip``, the names
#: directly under it to leave alone; ``history``, for Claude's shared ``projects/``; and
#: ``databases``, to leave this user's PostgreSQL data directories as they are, with all they hold.
#: PostgreSQL starts only from one of mode 0700 or 0750, so an opened one would not start again. One
#: is known by its ``PG_VERSION`` and by such a mode, since tools make other directories 0700 too. A
#: directory of another UID's that this user cannot search is skipped: an installation snapshot
#: holds the installer's files, and ``mkdir -m 700`` in one member's turn must not fail every other
#: member's. Not in ``history``, whose directories a later resume reads and would miss without a
#: word. That root alone may be absent.
#:
#: An entry that already has its bits is left alone: no chmod, and no new ctime for Git's index to
#: re-check. A mount is not entered. An entry that is gone by the time the walk reaches it is no
#: failure: a command left in the background, or a sibling's turn, deletes files meanwhile. Any other
#: failure is reported once the walk ends, by the root's name only, since a hostile tree could make
#: it print without bound.
_OPEN_TO_GROUP_PROGRAM = r"""
import json, os, resource, stat, sys

me = int(sys.argv[1])
PINNED = os.O_PATH | os.O_NOFOLLOW
LISTED = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

def missing_bits(info):
    if info.st_uid != me:
        return 0
    if stat.S_ISDIR(info.st_mode):
        return 0o2070 & ~info.st_mode
    return 0o060 & ~info.st_mode if stat.S_ISREG(info.st_mode) else 0

def is_database(info, pinned):
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o027:
        return False
    try:
        version = os.stat('PG_VERSION', dir_fd=pinned, follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISREG(version.st_mode)

def open_to_group(name, parent, databases):
    # Whether the entry is a database, which is left alone.
    pinned = os.open(name, PINNED, dir_fd=parent)
    try:
        info = os.fstat(pinned)
        missing = missing_bits(info)
        if missing and databases and is_database(info, pinned):
            return True
        if missing:
            os.chmod('/proc/self/fd/%d' % pinned, stat.S_IMODE(info.st_mode) | missing)
        return False
    finally:
        os.close(pinned)

def enter(name, parent, history):
    # The directory's descriptor, or None for one a sibling keeps to itself.
    try:
        directory = os.open(name, LISTED, dir_fd=parent)
    except PermissionError:
        owner = os.stat(name, dir_fd=parent, follow_symlinks=False).st_uid
        if history or owner == me:
            raise
        return None
    if (
        history
        or os.fstat(directory).st_uid == me
        or os.access('.', os.X_OK, dir_fd=directory)
    ):
        return directory
    os.close(directory)
    return None

def open_entries(directory, device, skip, databases):
    # The subdirectories to enter next, and whether every entry was dealt with.
    below, complete = [], True
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name in skip:
                continue
            try:
                info = entry.stat(follow_symlinks=False)
                if missing_bits(info) and open_to_group(entry.name, directory, databases):
                    continue
                if stat.S_ISDIR(info.st_mode) and info.st_dev == device:
                    below.append(entry.name)
            except FileNotFoundError:
                pass
            except OSError:
                complete = False
    return below, complete

def walk(root, skip, history, databases):
    above, name = os.path.split(root)
    try:
        parent = os.open(above, PINNED | os.O_DIRECTORY)
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except OSError:
        return history
    if not stat.S_ISDIR(info.st_mode):
        return True
    complete = True
    try:
        open_to_group(name, parent, False)
    except OSError:
        complete = False
    levels = [(parent, [name])]
    while levels:
        parent, names = levels[-1]
        if not names:
            os.close(parent)
            levels.pop()
            continue
        try:
            directory = enter(names.pop(), parent, history)
            if directory is None:
                continue
            levels.append((directory, []))
            skipped = skip if len(levels) == 2 else ()
            below, dealt_with = open_entries(directory, info.st_dev, skipped, databases)
            levels[-1][1].extend(below)
            complete = complete and dealt_with
        except FileNotFoundError:
            pass
        except OSError:
            complete = False
    return complete

# One descriptor stays open per level of the tree.
hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
for tree in json.loads(sys.argv[2]):
    if not walk(**tree):
        sys.exit('files under %s could not be opened to the group' % tree['root'])
"""


def _group_walk(
    root: str, *, skip: tuple[str, ...] = (), history: bool = False, databases: bool = False
) -> dict[str, Any]:
    """One walk of :data:`_OPEN_TO_GROUP_PROGRAM`."""
    return {"root": root, "skip": skip, "history": history, "databases": databases}


#: Opens the imported tree. A data directory in it is opened as well: it belongs to the sandbox user,
#: which no agent runs as, so no agent could start or read it.
SHARED_WORKSPACE_PERMISSIONS_SCRIPT = (
    f'set -eu; python3 -I -c {shlex.quote(_OPEN_TO_GROUP_PROGRAM)} "$(id -u)" '
    f"{shlex.quote(json.dumps([_group_walk(CHAT_WORKDIR), _group_walk(CHAT_STATE_DIR)]))}; "
    f"if test -d {CHAT_WORKDIR}/.git; then "
    f"git -C {CHAT_WORKDIR} config core.sharedRepository group; "
    f"else for gitdir in {CHAT_WORKDIR}/*/.git; do "
    'if test -d "$gitdir"; then git -C "${gitdir%/.git}" config core.sharedRepository group; fi; '
    "done; fi"
)
_FULL_OBJECT_ID = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
#: Left in ``/uploads`` for the agent when files of the conversation could not be written there.
SKIPPED_UPLOADS_NOTE = "FILES-NOT-IMPORTED.txt"


def _import_base_script() -> str:
    """Imports the bundle on stdin, whose HEAD is the commit ``$1`` (``$2`` is ``$1^{commit}``).

    A workspace without a repository gets one, with ``$WORKSPACE_BRANCH`` checked out and
    ``$BASE_BRANCH``, if any, on that commit. It is made beside ``.git`` and moved there whole, so
    a failed import leaves nothing half made. A repository that Git cannot read is left alone: it
    may hold the agent's commits. Two chats of one sandbox may run this at the same time.
    """
    return f"""set -eu
expected="$1"; object="$2"; new=
umask 077
# What a killed import left. One that still runs is younger: it has five minutes.
find {ACTIVATION_TMPFS} -maxdepth 1 -name 'base-*.bundle' -mmin +10 -delete \
  2>/dev/null || true
bundle=$(mktemp {ACTIVATION_TMPFS}/base-XXXXXX.bundle)
trap 'rm -rf "$bundle" ${{new:+"$new"}}' EXIT HUP INT TERM
cat > "$bundle"
if ! git rev-parse --git-dir >/dev/null 2>&1; then
  # Without a target, a link is no repository either.
  if [ -L .git ] && [ ! -e .git ]; then rm -f .git || true; fi
  if [ ! -e .git ] || rmdir .git 2>/dev/null; then
    # Every agent of the sandbox shares it through the group.
    new=$(mktemp -d "$PWD/.git-new-XXXXXX")
    umask 007
    git init --quiet --shared=group "$new"
    export GIT_DIR="$new/.git" GIT_WORK_TREE="$PWD"
  fi
fi
set -- $(git bundle list-heads "$bundle" HEAD)
test "$#" -eq 2; test "$1" = "$expected"; test "$2" = HEAD
# Not ``git bundle unbundle``: it reads every ref first and stops at one whose commit is gone,
# which can be the commit this import brings back. Git 2.39 always does, a later one only for a
# bundle that needs a commit from here.
unbundle() {{
  for needed in $(LC_ALL=C sed -n '/^$/q; s/^-\\([0-9a-f]*\\).*/\\1/p' "$bundle"); do
    git cat-file -e "$needed^{{commit}}"
  done
  LC_ALL=C sed '1,/^$/d' "$bundle" | git index-pack --stdin --fix-thin >/dev/null
}}
unbundle
git cat-file -e "$object"
if [ -n "$new" ]; then
  # The bundle ends where the host's shallow checkout did: Git has to know which commits lack
  # their parents, or it fails on the history.
  parents() {{ git cat-file commit "$1" 2>/dev/null | sed -n '/^$/q; s/^parent //p'; }}
  for commit in "$expected" $(parents "$expected"); do
    for parent in $(parents "$commit"); do
      git cat-file -e "$parent" 2>/dev/null || {{ echo "$commit"; break; }}
    done
  done | sort -u > "$new/shallow"
  if [ -s "$new/shallow" ]; then mv "$new/shallow" "$GIT_DIR/shallow"; fi
  mkdir -p "$GIT_DIR/info"
  echo '/.git-new-*/' >> "$GIT_DIR/info/exclude"
  if [ "$expected" = {TEMPORARY_WORKSPACE_BASE_SHA} ]; then
    printf '%s\\n' {shlex.join(TEMPORARY_WORKSPACE_IGNORES)} >> "$GIT_DIR/info/exclude"
  fi
  git symbolic-ref HEAD "refs/heads/$WORKSPACE_BRANCH"
  git update-ref HEAD "$expected"
  if [ -n "$BASE_BRANCH" ] && git check-ref-format --branch "$BASE_BRANCH" >/dev/null 2>&1; then
    git update-ref --no-deref "refs/heads/$BASE_BRANCH" "$expected"
  fi
  git read-tree HEAD
  # A submodule's repository was inside the deleted one. Git reads nothing past the file that
  # still names it; without that file the submodule counts as not initialised. A file that names
  # any other place stays.
  git -c core.quotePath=false ls-files --stage | sed -n 's/^160000 [^\t]*\t//p' |
    while IFS= read -r path; do
      if [ -L "$path" ] || [ -L "$path/.git" ] || [ ! -f "$path/.git" ]; then continue; fi
      target=$(sed -n 's/\\r$//; s/^gitdir: //p' -- "$path/.git" 2>/dev/null) || continue
      case "$target" in /*) ;; *) target="$PWD/$path/$target" ;; esac
      target=$(realpath -m -- "$target") || continue
      case "$target" in "$(pwd -P)"/.git/modules/*) ;; *) continue ;; esac
      [ -e "$target" ] || rm -f -- "$path/.git" || true
    done
  # Now, once, and not in every view. It fails where a file differs, which is the agent's work.
  git update-index -q --refresh >/dev/null || true
  if ! mv -T "$GIT_DIR" .git 2>/dev/null; then
    # Another chat's import was first: its repository is the one both share.
    unset GIT_DIR GIT_WORK_TREE
    unbundle
    git cat-file -e "$object"
  fi
fi
"""


@contextlib.contextmanager
def _writable_uploads(archive: BinaryIO) -> Iterator[BinaryIO]:
    """An upload archive without the files whose names the sandbox cannot write.

    The control plane refuses such a name when a file is attached. One that a conversation holds
    all the same must not stop it: every later turn would import the file again and fail.
    """
    start = archive.tell()
    with tarfile.open(fileobj=archive, mode="r:") as uploads:
        skipped = [
            member.name
            for member in uploads
            if member.isfile() and upload_name_too_long(member.name)
        ]
    # By way of the end: a seek within Python's read buffer would not move the descriptor itself,
    # which is what ``docker cp`` reads from.
    archive.seek(0, os.SEEK_END)
    archive.seek(start)
    if not skipped:
        yield archive
        return
    logger.warning(
        "uploads with names the sandbox cannot write were skipped",
        extra={"event": "sandbox_uploads_skipped", "files": len(skipped)},
    )
    with tempfile.TemporaryFile(prefix="cloud-agent-uploads-") as writable:
        _copy_writable_uploads(archive, writable, skipped=skipped)
        writable.seek(0)
        yield writable


def _copy_writable_uploads(archive: BinaryIO, writable: BinaryIO, *, skipped: list[str]) -> None:
    """Copy what the sandbox can write, with a note that names what is ``skipped``."""
    note = (
        "These files are attached to this conversation but are not in this directory, because a "
        f"file or folder name in their path is longer than {MAX_UPLOAD_NAME_BYTES} bytes. The "
        "user can shorten the name and attach the file again.\n\n"
        + "".join(f"- {json.dumps(path, ensure_ascii=False)}\n" for path in skipped)
    ).encode()
    header = tarfile.TarInfo(SKIPPED_UPLOADS_NOTE)
    header.size, header.mode = len(note), 0o444
    with (
        tarfile.open(fileobj=archive, mode="r:") as uploads,
        tarfile.open(
            fileobj=writable, mode="w", format=tarfile.PAX_FORMAT, encoding="utf-8"
        ) as kept,
    ):
        # First, so that an upload of the same name replaces it.
        kept.addfile(header, io.BytesIO(note))
        for member in uploads:
            if not upload_name_too_long(member.name):
                kept.addfile(member, uploads.extractfile(member))


#: What Docker's own output says when a write of the daemon or the client found the disk full.
_DISK_FULL_TEXTS: Final = {
    "no space left on device": errno.ENOSPC,
    "disk quota exceeded": errno.EDQUOT,
}


def _disk_full_error(output: str) -> OSError | None:
    """The error under a Docker command that a full disk or quota ended, or ``None``."""
    text = output.lower()
    for phrase, number in _DISK_FULL_TEXTS.items():
        if phrase in text:
            return OSError(number, os.strerror(number))
    return None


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


class SandboxFiles:
    """Keep a chat's shared workspace and member homes, and copy trees in and out."""

    def __init__(self, commands: SandboxCommands) -> None:
        self.commands = commands
        self.exact = commands.exact
        self.backend = commands.backend

    def prepare_shared_workspace(self, spec: ChatSandboxSpec) -> None:
        """Make the imported owner tree writable through the shared group."""
        result = self.commands.exec_capture(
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
        result = self.commands.exec_capture(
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
        validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        # Private homes are never widened, not even by their owner: their config and plugins run
        # with that member's credentials at every process start. Of /agent-state/claude only
        # projects/ is shared, so only it is opened.
        private = tuple(posixpath.basename(path) for path in PRIVATE_MEMBER_HOME_COLLECTIONS)
        walks = [
            _group_walk(CHAT_WORKDIR, databases=True),
            _group_walk(CHAT_STATE_DIR, skip=(".platform", "claude", *private), databases=True),
            _group_walk(CLAUDE_SHARED_PROJECTS_DIR, history=True),
        ]
        result = self.commands.exec_capture(
            spec,
            ["python3", "-I", "-c", _OPEN_TO_GROUP_PROGRAM, str(user_uid), json.dumps(walks)],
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
            result = self.commands.exec_capture(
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
            result = self.commands.exec_capture(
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
        base_ref: str | None = None,
        env: dict[str, str] | None = None,
        workdir: str = CHAT_WORKDIR,
    ) -> None:
        """Import a follow-up's base objects without changing workspace Git state.

        The import adds objects only: HEAD, refs, the index and files stay. Where the
        agent deleted the repository, a new one takes its place, on that commit and beside the
        files as they are: no later turn could start without one. It has the branches of a new
        chat's workspace, ``base_ref`` included.
        """
        if bundle.seek(0, os.SEEK_END) == 0:
            raise ValueError("base bundle must be non-empty")
        bundle.seek(0)
        if not _FULL_OBJECT_ID.fullmatch(commit):
            raise ValueError("base bundle commit must be a full Git object id")
        branch = (
            TEMPORARY_WORKSPACE_BRANCH
            if commit == TEMPORARY_WORKSPACE_BASE_SHA
            else branch_name_for(spec.thread_id)
        )
        # A partial clone fetches a missing prerequisite through a transport the workspace's own
        # config names (``remote.*.uploadpack``, ``core.sshCommand``). An empty
        # ``GIT_ALLOW_PROTOCOL`` allows none, whatever ``protocol.*.allow`` says.
        result = self.commands.exec_capture(
            spec,
            ["/bin/sh", "-c", _import_base_script(), "sh", commit, f"{commit}^{{commit}}"],
            env={
                **(env or {}),
                "GIT_ALLOW_PROTOCOL": "",
                "WORKSPACE_BRANCH": branch,
                "BASE_BRANCH": base_ref or "",
            },
            workdir=workdir,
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
        process. An upload the sandbox cannot write is left out (:func:`_writable_uploads`).
        """
        self.exact.require(spec)
        self._validate_container_path(path)
        if path == CHAT_UPLOADS_DIR and not isinstance(archive, bytes):
            with _writable_uploads(archive) as uploads:
                self._copy_archive_in(spec, path, uploads)
        else:
            self._copy_archive_in(spec, path, archive)

    def _copy_archive_in(self, spec: ChatSandboxSpec, path: str, archive: bytes | BinaryIO) -> None:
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
                ) from _disk_full_error(detail)
        return total

    @staticmethod
    def _validate_container_path(path: str) -> None:
        if not path.startswith("/") or "\x00" in path:
            raise ValueError("container archive path must be absolute")

"""Bounded workspace file I/O through a retained container's exec boundary.

The sandbox manager cannot resolve a host path for retained chats, so these helpers run a
fixed, unprivileged program inside the exact labelled container. Request data is passed as
argv/stdin, never interpolated into code or a shell command.
"""

from __future__ import annotations

import contextlib
import secrets
import signal
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE, SandboxNotRunning
from cloud_agent_host.container.environment_process import ACTION_UIDS, ENVIRONMENT_UIDS
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.manager_api.workspace_commands import log_command_failure
from cloud_agent_shared.contract.call import CONFLICT, UNAVAILABLE
from cloud_agent_shared.contract.manager_workspaces import (
    FAILED,
    MALFORMED,
    NO_ROOM,
    PATH_MISSING,
    REPOSITORY_CLOSED,
    TOO_LARGE,
)

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Sequence

    from cloud_agent_host.container.retained_backend import RetainedChatBackend
    from cloud_agent_shared.contract.call import Refusal
    from cloud_agent_shared.operation_profiling import StageObserver


class RetainedWorkspaceError(SandboxError):
    """A bounded owner-facing workspace failure."""

    def __init__(self, refusal: Refusal, message: str) -> None:
        super().__init__(message)
        self.refusal = refusal
        self.status_code = refusal.status
        self.message = message


#: The head of each program below: ``within_closed`` says whether an opened folder belongs to one of
#: the closed repositories. The programs follow no link, so a path leads into such a folder only
#: through a folder they open, whatever name it has. A closed folder that was itself made a link is
#: the one the link leads to. A folder also belongs to the repository its ``.git`` leads to, as
#: another checkout of it does.
#:
#: Each name is ``folder=owner/name`` for a closed repository, and has a ``+`` before it for an open
#: one (:func:`cloud_agent_shared.workspace_browser.repository_folders`). A renamed folder stays
#: closed: what a folder belongs to is told by the remote of the checkout around it. One that names
#: none of the chat's repositories cannot be told apart from a closed repository that is not at its
#: place, so it is closed for as long as one is not.
_CLOSED_FOLDERS = r"""
import functools, os, re, stat

def contents(path):
    # Never waits, as the open of a pipe would.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return b""
        return os.read(fd, 1 << 20)
    finally:
        os.close(fd)

def first_line(path):
    return contents(path).rstrip(b"\r\n")

def git_folders(folder):
    # The folder's own Git directory, and the one it shares with the repository's other checkouts.
    folder = os.fsencode(folder)
    git = os.path.join(folder, b".git")
    try:
        if not os.path.isdir(git):
            line = first_line(git)
            if not line.startswith(b"gitdir:"):
                return []
            git = os.path.join(folder, line[len(b"gitdir:"):].strip())
        found = [os.path.realpath(git)]
    except OSError:
        return []
    try:
        found.append(os.path.realpath(
            os.path.join(found[0], first_line(os.path.join(found[0], b"commondir")))
        ))
    except OSError:
        pass
    return found

def identity(info):
    return (info.st_dev, info.st_ino)

def remotes(git):
    # The repositories that a Git directory names as its remotes.
    try:
        text = contents(os.path.join(git, b"config")).decode("utf-8", "replace")
    except OSError:
        return {}
    found, name = {}, None
    for line in text.splitlines():
        section = re.match(r'\s*\[\s*(?:remote\s+"(.*)"|[^]]*)\s*\]', line)
        if section:
            name = section[1]
            line = line[section.end():]
        url = re.match(r'\s*url\s*=\s*"?([^\s"]+)', line, re.IGNORECASE)
        if url and name is not None:
            parts = re.split("[/:]", url[1].rstrip("/").lower())
            found[name] = "/".join(parts[-2:]).removesuffix(".git")
    return found

# The browser's own folder, which holds no repository, counts as an open one.
SCREENSHOTS = "+"

def which_of_ours(git):
    # Which of the chat's repositories it is, by its origin first.
    found = remotes(git)
    ours = [repo for repo in found.values() if repo in chat]
    if found.get("origin") in ours:
        return found["origin"]
    return max(ours, key=chat.get, default=None)

@functools.cache
def repository(folder):
    # That of the nearest checkout, or Git directory, that the folder is in.
    if folder == root_path:
        return None
    git = git_folders(folder)
    if not git and os.path.isfile(folder + "/HEAD") and os.path.isdir(folder + "/objects"):
        git = [os.fsencode(folder)]
    if not git and folder == os.path.join(root_path, ".cloud-agent-artifacts"):
        return SCREENSHOTS
    return which_of_ours(git[-1]) if git else repository(os.path.dirname(folder))

def elsewhere(name, repo):
    git = git_folders(os.path.join(root_path, name))
    return not git or which_of_ours(git[-1]) != repo

def identities(root_path, names):
    global chat, missing
    # Whether each repository of the chat is closed.
    chat, missing = {SCREENSHOTS: False}, False
    folders = []
    for entry in names:
        name, _, repo = entry.partition("=")
        if repo:
            chat[repo] = name[0] != "+"
        if name[0] != "+":
            folders.append((name, repo))
    missing = any(repo and elsewhere(name, repo) for name, repo in folders)
    found = set()
    for name, _ in folders:
        folder = os.path.join(root_path, name)
        for place in [folder, *git_folders(folder)]:
            try:
                found.add(identity(os.stat(place)))
            except OSError:
                continue
    return found

def leads_into_closed(place):
    # A Git directory that is gone still names the folder it was in.
    while True:
        try:
            if identity(os.stat(place)) in closed:
                return True
        except OSError:
            pass
        above = os.path.dirname(place)
        if above == place:
            return False
        place = above

def within_closed(fd, folder):
    if not closed and not missing:
        return False
    if identity(os.fstat(fd)) in closed or any(map(leads_into_closed, git_folders(folder))):
        return True
    folder = os.path.normpath(folder)
    return folder != root_path and chat.get(repository(folder), missing)
"""

#: Why the programs may not open or change something, and who can put it right: only the user that
#: a file or folder belongs to. The agents' users start at ``MEMBER_UID_BASE``.
_REFUSALS = (
    f"AGENTS = range({MEMBER_UID_BASE}, {MEMBER_UID_BASE + 100})"
    r"""
import os

def refusal(kind, info, what, bits):
    if info.st_uid == os.getuid():
        remedy = "Run chmod u+%s on it in a terminal." % bits
    elif info.st_uid in AGENTS:
        remedy = "Ask the agent to run chmod g+%s on it." % bits
    else:
        remedy = "The script or program that made it has to run chmod g+%s on it." % bits
    return "The permissions of this %s %s. %s" % (kind, what, remedy)

def private(kind, info, bits):
    return refusal(kind, info, "keep it closed to you", bits)
"""
)

_READ_PROGRAM = (
    _CLOSED_FOLDERS
    + _REFUSALS
    + r"""
import base64, json, os, stat, sys

root_path, relative, max_raw, entries_raw, *rest = sys.argv[1:]
mode = rest[:1]
# The users whose files the owner's save may change (_savers).
savers = rest[1].split(",") if rest[1:] else []
closed = identities(root_path, rest[2:])
max_bytes = int(max_raw)
max_entries = int(entries_raw)
# "images": answer only a passive raster image, under its own larger bound.
images_only = mode == ["images"]
# "bytes": answer any file as base64 alone, under a larger bound too.
bytes_only = mode == ["bytes"]

def emit(value):
    print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))

def fail(code, message):
    emit({"error": message})
    raise SystemExit(code)

def can_save(fd, info):
    # A save runs as this user or, for a file it may only read, as the user the file belongs to.
    if os.access("/proc/self/fd/%d" % fd, os.W_OK):
        return True
    return str(info.st_uid) in savers and bool(info.st_mode & stat.S_IWUSR)

parts = [] if not relative else relative.split("/")
if any(not part or part in (".", "..") for part in parts):
    fail(40, "workspace path is invalid")

opened = []
try:
    parent_fd = os.open(root_path, os.O_RDONLY | os.O_DIRECTORY)
    opened.append(parent_fd)
    folder = root_path
    for part in parts[:-1]:
        try:
            parent_fd = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=parent_fd,
            )
        except PermissionError:
            info = os.stat(part, dir_fd=parent_fd, follow_symlinks=False)
            if identity(info) in closed:
                fail(45, "workspace path is in a repository that is closed")
            fail(49, private("folder", info, "rwx"))
        except OSError:
            fail(40, "workspace path crosses an invalid directory")
        opened.append(parent_fd)
        folder = os.path.join(folder, part)
        if within_closed(parent_fd, folder):
            fail(45, "workspace path is in a repository that is closed")
    name = parts[-1] if parts else None
    try:
        info = os.fstat(parent_fd) if name is None else os.stat(
            name, dir_fd=parent_fd, follow_symlinks=False
        )
    except FileNotFoundError:
        fail(44, "workspace path does not exist")
    except PermissionError:
        fail(49, private("folder", os.fstat(parent_fd), "rwx"))
    except OSError:
        fail(49, "workspace path cannot be read")

    if stat.S_ISLNK(info.st_mode):
        emit({
            "path": relative, "kind": "symlink", "size": info.st_size,
            "writable": False, "source": "workspace", "omitted_reason": "symlink",
        })
    elif images_only and not stat.S_ISREG(info.st_mode):
        fail(49, "workspace path is not an image")
    elif bytes_only and not stat.S_ISREG(info.st_mode):
        fail(49, "workspace path is not a regular file")
    elif stat.S_ISDIR(info.st_mode):
        try:
            directory_fd = parent_fd if name is None else os.open(
                name,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=parent_fd,
            )
        except PermissionError:
            if identity(info) in closed:
                fail(45, "workspace path is in a repository that is closed")
            fail(49, private("folder", info, "rwx"))
        except OSError:
            fail(49, "workspace directory cannot be read")
        if directory_fd != parent_fd:
            opened.append(directory_fd)
        if within_closed(directory_fd, os.path.join(folder, name or "")):
            fail(45, "workspace path is in a repository that is closed")
        children = []
        omitted = False
        try:
            names = os.listdir(directory_fd)
        except OSError:
            fail(49, "workspace directory cannot be read")
        for child_name in names:
            if child_name == ".git":
                continue
            try:
                child_name.encode("utf-8")
            except UnicodeEncodeError:
                # Not UTF-8: no reply can name it, nor a request name it back.
                omitted = True
                continue
            try:
                child = os.stat(child_name, dir_fd=directory_fd, follow_symlinks=False)
            except OSError:
                continue
            children.append((child_name, child))
        children.sort(key=lambda item: (not stat.S_ISDIR(item[1].st_mode), item[0].casefold()))
        entries = []
        for child_name, child in children[:max_entries]:
            child_path = relative + "/" + child_name if relative else child_name
            kind = (
                "symlink" if stat.S_ISLNK(child.st_mode)
                else "directory" if stat.S_ISDIR(child.st_mode)
                else "file"
            )
            entries.append({
                "name": child_name,
                "path": child_path,
                "kind": kind,
                "size": None if kind == "directory" else child.st_size,
                "binary": False,
                "truncated": False,
                "status": None,
                "omitted_reason": "symlink" if kind == "symlink" else None,
            })
        emit({
            "path": relative,
            "kind": "directory",
            "entries": entries,
            "truncated": omitted or len(children) > max_entries,
            "writable": os.access("/proc/self/fd/%d" % directory_fd, os.W_OK),
            "source": "workspace",
        })
    elif not stat.S_ISREG(info.st_mode):
        fail(49, "workspace path is not a regular file")
    elif info.st_size > max_bytes:
        emit({
            "path": relative, "kind": "file", "content": None,
            "size": info.st_size, "binary": False, "truncated": True,
            "writable": False, "source": "workspace", "omitted_reason": "too_large",
        })
    else:
        try:
            # A FIFO swapped in since the check would block this open without O_NONBLOCK.
            file_fd = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd
            )
        except PermissionError:
            fail(49, private("file", info, "rw"))
        except OSError:
            fail(49, "workspace file cannot be read")
        opened.append(file_fd)
        opened_info = os.fstat(file_fd)
        if not stat.S_ISREG(opened_info.st_mode):
            fail(49, "workspace path is not a regular file")
        chunks = []
        size = 0
        while size <= max_bytes:
            chunk = os.read(file_fd, min(65536, max_bytes + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        raw = b"".join(chunks)
        if len(raw) > max_bytes:
            emit({
                "path": relative, "kind": "file", "content": None,
                "size": opened_info.st_size, "binary": False, "truncated": True,
                "writable": False, "source": "workspace", "omitted_reason": "too_large",
            })
        elif bytes_only:
            emit({
                "path": relative, "kind": "file",
                "content_base64": base64.b64encode(raw).decode("ascii"),
                "size": len(raw), "source": "workspace",
            })
        else:
            binary = b"\x00" in raw
            content = None
            if not binary:
                try:
                    content = raw.decode("utf-8")
                except UnicodeDecodeError:
                    binary = True
            # Sniff a small set of passive raster formats. Repository HTML
            # and SVG are never returned as an active preview media type.
            media_type = None
            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                media_type = "image/png"
            elif raw.startswith(b"\xff\xd8\xff"):
                media_type = "image/jpeg"
            elif raw.startswith((b"GIF87a", b"GIF89a")):
                media_type = "image/gif"
            elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
                media_type = "image/webp"
            if images_only and media_type is None:
                emit({
                    "path": relative, "kind": "file", "content": None,
                    "size": len(raw), "binary": binary, "truncated": False,
                    "writable": False, "source": "workspace",
                    "omitted_reason": "not_an_image",
                })
                raise SystemExit(0)
            emit({
                "path": relative, "kind": "file", "content": content,
                "content_base64": base64.b64encode(raw).decode("ascii")
                    if binary or media_type else None,
                "media_type": media_type,
                "size": len(raw), "binary": binary, "truncated": False,
                "writable": not binary and can_save(file_fd, opened_info),
                "source": "workspace",
                "omitted_reason": "binary" if binary else None,
            })
finally:
    for fd in reversed(opened):
        try:
            os.close(fd)
        except OSError:
            pass
"""
)


#: Where agents and their browser tools save screenshots (CLOUD_AGENT_ARTIFACTS_DIR).
ARTIFACTS_RELATIVE = ".cloud-agent-artifacts"
#: How large a file the image and the download read answer; the text preview stays smaller.
IMAGE_MAX_BYTES = 10 * 1024 * 1024
#: What a reply's JSON holds besides its content or entries, every path character escaped.
_REPLY_FIELDS_BYTES = 64 * 1024
#: What one listed entry's JSON holds besides the path it is listed under.
_LISTED_ENTRY_BYTES = 1024
#: What either read's exec may hold of stdout: a file at that bound, as base64.
_IMAGE_REPLY_BYTES = 4 * (IMAGE_MAX_BYTES // 3 + 1) + _REPLY_FIELDS_BYTES
#: Bounds of one image listing: images answered, newest first, and entries scanned.
ARTIFACT_IMAGES_MAX = 200
ARTIFACT_SCAN_MAX = 5000

_IMAGES_PROGRAM = (
    _CLOSED_FOLDERS
    + r"""
import json, os, stat, sys

root_path, artifacts, since_raw, max_raw, scan_raw, *names = sys.argv[1:]
closed = identities(root_path, names)
since = float(since_raw)
max_images = int(max_raw)
max_scan = int(scan_raw)
suffixes = (".png", ".jpg", ".jpeg", ".gif", ".webp")
images = []
scanned = 0
truncated = False

def walk(directory_fd, prefix, depth):
    global scanned, truncated
    if within_closed(directory_fd, os.path.join(root_path, prefix)):
        return
    try:
        names = sorted(os.listdir(directory_fd))
    except OSError:
        return
    for name in names:
        if scanned >= max_scan:
            truncated = True
            return
        scanned += 1
        try:
            name.encode("utf-8")
            info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        except (OSError, UnicodeEncodeError):
            continue
        path = prefix + "/" + name
        if stat.S_ISDIR(info.st_mode) and depth < 8:
            try:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=directory_fd)
            except OSError:
                continue
            try:
                walk(child, path, depth + 1)
            finally:
                os.close(child)
        elif (stat.S_ISREG(info.st_mode) and name.lower().endswith(suffixes)
              and info.st_mtime >= since):
            images.append({"path": path, "size": info.st_size, "modified_at": info.st_mtime})

try:
    root = os.open(root_path, os.O_RDONLY | os.O_DIRECTORY)
except OSError:
    print(json.dumps({"error": "workspace cannot be read"}))
    raise SystemExit(49)
try:
    try:
        top = os.open(artifacts, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
    except OSError:
        top = None
    if top is not None:
        try:
            walk(top, artifacts, 0)
        finally:
            os.close(top)
finally:
    os.close(root)
images.sort(key=lambda image: (-image["modified_at"], image["path"]))
if len(images) > max_images:
    truncated = True
print(json.dumps({"images": images[:max_images], "truncated": truncated},
                 ensure_ascii=False, separators=(",", ":")))
"""
)


#: How a save's program ends when it is not saved yet: its answer names the user who has to save, that
#: user cannot reach the folder, the file has to be written in place, someone wrote since the try
#: before, or the time was over. A code, since an answer that got lost must not pass for a save.
_BY_OWNER, _OUT_OF_REACH, _IN_PLACE, _CHANGED, _TOO_LATE = 60, 61, 62, 63, 64
#: Its one answer comes in one write: from a command whose input has ended, Kata passes on only the
#: first.
_WRITE_PROGRAM = (
    _CLOSED_FOLDERS
    + _REFUSALS
    + r"""
import errno, json, os, stat, sys, time

# savers: the users whose files the owner's save may change (_savers).
# expected: empty, or the file that a save as its own user has to find.
# temporary: the name of the new file beside the old one.
# step: empty; "settle" only tells how a save ended whose own command did not say; "in place" saves
#   as this user and into the file itself.
# before: empty, or what the save was first asked to replace (state).
# seconds: how long after its start the save may still change the file.
began = time.monotonic()
root_path, relative, max_raw, *rest = sys.argv[1:]
savers, expected, temporary, step, before, seconds, *names = rest or (
    "", "", ".cloud-agent-save-", "", "", "60"
)
closed = identities(root_path, names)
max_bytes = int(max_raw)
# Fork siblings use distinct UIDs and one shared GID, so every owner-authored
# file must remain writable by the whole chat group.
os.umask(0o002)
create_mode = 0o664
no_room = (errno.ENOSPC, errno.EDQUOT, errno.EFBIG)
parts = [] if not relative else relative.split("/")
if not parts or any(not part or part in (".", "..") for part in parts):
    raise SystemExit(40)
raw = sys.stdin.buffer.read(max_bytes + 1)
if len(raw) > max_bytes:
    raise SystemExit(43)
opened = []

def refuse(message):
    print(json.dumps({"error": message}))
    raise SystemExit(49)

def refuse_change(info):
    refuse(refusal("file", info, "do not let you change it", "rw"))

def named(info):
    return "%d:%d" % identity(info)

def state(info):
    # A file as its last writer left it.
    if info is None:
        return "none"
    return "%s:%d:%d" % (named(info), info.st_size, info.st_mtime_ns)

def answer(**values):
    # Once at most (_WRITE_PROGRAM).
    print(json.dumps(values), flush=True)

def still_wanted(info):
    # Right before the first change. A command that was stopped for a while goes on too late.
    if time.monotonic() - began > float(seconds):
        raise SystemExit(64)
    # Someone may have written since a try that was killed.
    if before and state(info) != before:
        raise SystemExit(63)

def open_readable(parent_fd):
    fd = os.open(
        parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd
    )
    opened.append(fd)
    return fd, os.fstat(fd)

def may_save(info):
    return str(info.st_uid) in savers.split(",") and info.st_mode & stat.S_IWUSR

def remove(name, parent_fd):
    try:
        os.unlink(name, dir_fd=parent_fd)
    except OSError:
        pass

def remove_abandoned(parent_fd):
    # What a save left behind whose sandbox ended before anyone could tidy up.
    for name in os.listdir(parent_fd):
        if name.startswith(".cloud-agent-save-"):
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and info.st_mtime < time.time() - 600:
                remove(name, parent_fd)

def write(fd):
    offset = 0
    while offset < len(raw):
        written = os.pwrite(fd, memoryview(raw)[offset:], offset)
        if written <= 0:
            raise SystemExit(49)
        offset += written

def attributes(fd):
    # The kernel ends a file's capabilities at a write.
    try:
        names = os.listxattr(fd)
    except OSError:
        return {}
    return {name: os.getxattr(fd, name) for name in names if name != "security.capability"}

def resembles(fd, parent_fd, existing):
    # Gives the new file what the old one has besides its content; whether all of it could be.
    old_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    opened.append(old_fd)
    old = os.fstat(old_fd)
    if not stat.S_ISREG(old.st_mode):
        raise SystemExit(49)
    if identity(old) != identity(existing):
        raise SystemExit(42)
    if os.fstat(fd).st_gid != existing.st_gid:
        os.fchown(fd, -1, existing.st_gid)
    wanted, given = attributes(old_fd), attributes(fd)
    for name in given.keys() - wanted.keys():
        os.removexattr(fd, name)
    for name, value in wanted.items():
        if given.get(name) != value:
            os.setxattr(fd, name, value)
    # A write by a user ends set-user-ID and set-group-ID too.
    mode = stat.S_IMODE(existing.st_mode) & 0o1777
    os.fchmod(fd, mode)
    info = os.fstat(fd)
    return (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (
        existing.st_uid, existing.st_gid, mode
    )

def save_beside(parent_fd, existing):
    # Writes a new file beside the old one and gives it the name, so that the name always leads to
    # the whole old content or the whole new one. False when only the old file itself will do.
    if existing is not None and existing.st_nlink > 1:
        return False
    try:
        remove_abandoned(parent_fd)
    except OSError:
        pass
    try:
        fd = os.open(
            temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd
        )
    except OSError as exc:
        if exc.errno in no_room:
            raise SystemExit(47)
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            return False
        refuse("The file could not be saved, and it was not changed. Save it again.")
    opened.append(fd)
    # For the try after this one, if this one is killed.
    answer(state=state(existing), in_place=False)
    try:
        write(fd)
        if existing is None:
            os.fchmod(fd, create_mode)
        elif not resembles(fd, parent_fd, existing):
            raise SystemExit(62)
        # NFS can say only here that it had no room.
        os.fsync(fd)
        if existing is None:
            still_wanted(None)
            # Never in place of a file that came to be meanwhile.
            os.link(temporary, parts[-1], src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            return True
        now = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if identity(now) != identity(existing) or now.st_nlink > 1:
            raise SystemExit(42)
        still_wanted(now)
        os.rename(temporary, parts[-1], src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        return True
    except (FileExistsError, FileNotFoundError):
        raise SystemExit(42)
    except OSError as exc:
        raise SystemExit(47 if exc.errno in no_room else 62)
    finally:
        remove(temporary, parent_fd)

def settle(parent_fd, existing):
    # Whether the name leads to the content that was to be saved. Nothing of the save is left.
    remove(temporary, parent_fd)
    saved = False
    if existing is not None and stat.S_ISREG(existing.st_mode) and existing.st_size == len(raw):
        fd, _ = open_readable(parent_fd)
        with open(fd, "rb", closefd=False) as handle:
            saved = handle.read(len(raw) + 1) == raw
    answer(saved=saved, state=state(existing))
    raise SystemExit(0)

def hand_over(parent_fd, existing):
    # The user that the file belongs to saves it, if it is one of savers. This one may not write
    # it, or could only replace it by a file of its own.
    try:
        _, info = open_readable(parent_fd)
    except OSError:
        refuse(private("file", existing, "rw"))
    if not stat.S_ISREG(info.st_mode) or not may_save(info):
        refuse_change(info)
    answer(owner=info.st_uid, file=named(info))
    raise SystemExit(60)

try:
    parent_fd = os.open(root_path, os.O_RDONLY | os.O_DIRECTORY)
    opened.append(parent_fd)
    folder = root_path
    for part in parts[:-1]:
        try:
            parent_fd = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=parent_fd,
            )
        except PermissionError:
            info = os.stat(part, dir_fd=parent_fd, follow_symlinks=False)
            if identity(info) in closed:
                raise SystemExit(45)
            if expected:
                raise SystemExit(61)
            refuse(private("folder", info, "rwx"))
        except OSError:
            raise SystemExit(40)
        opened.append(parent_fd)
        folder = os.path.join(folder, part)
        if within_closed(parent_fd, folder):
            raise SystemExit(45)
    try:
        existing = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        existing = None
    except PermissionError:
        refuse(private("folder", os.fstat(parent_fd), "rwx"))
    except OSError:
        raise SystemExit(49)
    if step == "settle":
        settle(parent_fd, existing)
    if before and state(existing) != before:
        raise SystemExit(63)
    if expected and existing is None:
        raise SystemExit(42)
    if existing is not None and not stat.S_ISREG(existing.st_mode):
        raise SystemExit(49)
    if expected:
        # By the name that is about to be replaced, and below by what was opened.
        if named(existing) != expected or existing.st_uid != os.getuid():
            raise SystemExit(42)
    elif existing is not None and existing.st_uid != os.getuid():
        if existing.st_nlink == 1 and may_save(existing) and step != "in place":
            hand_over(parent_fd, existing)
    # A rename asks for no permission on the file it replaces.
    own = existing is not None and existing.st_uid == os.getuid()
    if step != "in place" and (existing is None or own and existing.st_mode & stat.S_IWUSR):
        if save_beside(parent_fd, existing):
            raise SystemExit(0)
    # In place, for a file with another name, or one in a folder that takes no new file.
    # No O_TRUNC: the old content stays until the new content has room.
    # O_NONBLOCK keeps a FIFO swapped in since the check from blocking the
    # open, and O_EXCL makes a file this program creates one it may remove.
    # Not O_WRONLY: where the filesystem has no fallocate, posix_fallocate
    # reads the file to find which blocks to write.
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    if existing is None:
        still_wanted(None)
        flags |= os.O_EXCL
    try:
        if expected:
            readable_fd, found = open_readable(parent_fd)
            if named(found) != expected or found.st_uid != os.getuid():
                raise SystemExit(42)
            # The very file that was compared, whatever its name leads to by now.
            file_fd = os.open("/proc/self/fd/%d" % readable_fd, os.O_RDWR | os.O_NONBLOCK)
        else:
            file_fd = os.open(parts[-1], flags, create_mode, dir_fd=parent_fd)
    except PermissionError:
        if existing is None:
            refuse(
                refusal("folder", os.fstat(parent_fd), "do not let you make files in it", "rwx")
            )
        if expected or step == "in place":
            refuse_change(existing)
        hand_over(parent_fd, existing)
    except OSError as exc:
        raise SystemExit(47 if exc.errno in no_room else 49)
    opened.append(file_fd)
    original = os.fstat(file_fd)
    if not stat.S_ISREG(original.st_mode):
        raise SystemExit(49)
    if existing is not None:
        still_wanted(original)
    # Said before the first change: a command that ends early leaves this file partly written.
    answer(state=state(existing), in_place=True)
    # Reserve the new content's blocks before overwriting any old byte, so a
    # full disk or quota leaves the file exactly as it was. NFS can report
    # either only once the reservation is flushed.
    try:
        if raw:
            os.posix_fallocate(file_fd, 0, len(raw))
            os.fsync(file_fd)
    except OSError as exc:
        try:
            if existing is None:
                os.unlink(parts[-1], dir_fd=parent_fd)
            else:
                os.ftruncate(file_fd, original.st_size)
        except OSError:
            pass
        raise SystemExit(47 if exc.errno in no_room else 49)
    try:
        write(file_fd)
        os.ftruncate(file_fd, len(raw))
        os.fsync(file_fd)
    except OSError as exc:
        # Reserved blocks need not cover an overwrite where blocks are shared
        # (copy-on-write), so room can still run out after old bytes were replaced.
        if exc.errno in no_room:
            raise SystemExit(48)
        raise
finally:
    for fd in reversed(opened):
        try:
            os.close(fd)
        except OSError:
            pass
"""
)


def _read_reply_limit(relative: str, *, max_preview_bytes: int, max_directory_entries: int) -> int:
    """What a read's exec may hold of stdout: the largest reply an honest tree gives.

    JSON escapes a content byte to at most six, and an image file also travels as base64. A
    reply past this fails the read instead of being held by the sandbox manager.
    """
    content = 6 * max_preview_bytes + 4 * (max_preview_bytes // 3 + 1)
    entry = _LISTED_ENTRY_BYTES + len(relative.encode("utf-8", "surrogatepass"))
    return max(content, max_directory_entries * entry) + _REPLY_FIELDS_BYTES


def _error_from_result(returncode: int, stdout: bytes, stderr: bytes) -> RetainedWorkspaceError:
    messages = {
        40: (MALFORMED, "workspace path crosses an invalid directory"),
        42: (
            CONFLICT,
            "The file was replaced while it was saved. Open it again and save once more.",
        ),
        43: (TOO_LARGE, "file exceeds the workspace write limit"),
        44: (PATH_MISSING, "workspace path does not exist"),
        45: (REPOSITORY_CLOSED, "workspace path is in a repository that is closed"),
        47: (NO_ROOM, "workspace has no room for this file; it was not changed"),
        48: (NO_ROOM, "workspace ran out of room while writing this file; it may be incomplete"),
        49: (CONFLICT, "workspace path cannot be accessed"),
    }
    refusal, message = messages.get(returncode, (FAILED, "retained workspace operation failed"))
    body = None
    with contextlib.suppress(ValueError):
        body = load_guest_json(stdout.decode("utf-8"))
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        message = body["error"]
    elif refusal is FAILED:
        log_command_failure(returncode, stderr.decode("utf-8", "replace"))
    return RetainedWorkspaceError(refusal, message)


def _savers(backend: RetainedChatBackend) -> tuple[int, ...]:
    """The users whose files an owner's save may change: the sandbox's agents and environment."""
    members = range(MEMBER_UID_BASE, MEMBER_UID_BASE + backend.spec.resident_slot_capacity)
    return (*members, *ENVIRONMENT_UIDS, *ACTION_UIDS)


def _listed(uids: tuple[int, ...]) -> str:
    return ",".join(map(str, uids))


_EXEC_S = 60.0
#: What Docker, or a shell, answers for a command that a signal ended.
_KILLED = (-signal.SIGKILL, -signal.SIGTERM, 128 + signal.SIGKILL, 128 + signal.SIGTERM)


def _run_program(
    backend: RetainedChatBackend, program: str, *args: str, **options: Any
) -> dict[str, Any] | None:
    """Run a helper program; its JSON object, or ``None`` when it printed nothing."""
    return _payload(_execute(backend, program, *args, **options))


def _execute(
    backend: RetainedChatBackend, program: str, *args: str, **options: Any
) -> subprocess.CompletedProcess[bytes]:
    return backend.manager.exec_capture(
        backend.spec,
        ["/usr/bin/python3", "-I", "-c", program, CHAT_WORKDIR, *args],
        # From / with -I, no repository-controlled module can be imported.
        workdir="/",
        **{"timeout_s": _EXEC_S, **options},
    )


def _payload(result: subprocess.CompletedProcess[bytes]) -> dict[str, Any] | None:
    if result.returncode != 0:
        raise _error_from_result(result.returncode, result.stdout, result.stderr)
    if not result.stdout:
        return None
    try:
        payload = load_guest_json(result.stdout.decode("utf-8"))
    except ValueError as exc:
        raise RetainedWorkspaceError(FAILED, "retained workspace returned invalid data") from exc
    return payload if isinstance(payload, dict) else None


def read_retained_file(
    backend: RetainedChatBackend,
    relative: str,
    *,
    max_preview_bytes: int,
    max_directory_entries: int,
    observer: StageObserver | None = None,
    closed: Sequence[str] = (),
    timeout_s: float = _EXEC_S,
) -> dict[str, Any]:
    """Read one normalized path without following a repository symlink.

    ``closed`` here and below names the folders of repositories that the owner may not read now. A
    path that leads into one is refused.
    """
    payload = _run_program(
        backend,
        _READ_PROGRAM,
        relative,
        str(max_preview_bytes),
        str(max_directory_entries),
        "text",
        _listed(_savers(backend)),
        *closed,
        observer=observer,
        timeout_s=timeout_s,
        max_stdout_bytes=_read_reply_limit(
            relative,
            max_preview_bytes=max_preview_bytes,
            max_directory_entries=max_directory_entries,
        ),
    )
    if payload is None or "kind" not in payload:
        raise RetainedWorkspaceError(FAILED, "retained workspace returned invalid data")
    return payload


def _read_whole(
    backend: RetainedChatBackend, relative: str, mode: str, closed: Sequence[str]
) -> dict[str, Any]:
    payload = _run_program(
        backend,
        _READ_PROGRAM,
        relative,
        str(IMAGE_MAX_BYTES),
        "1",
        mode,
        "",
        *closed,
        max_stdout_bytes=_IMAGE_REPLY_BYTES,
    )
    if payload is None or payload.get("kind") not in {"file", "symlink"}:
        raise RetainedWorkspaceError(FAILED, "retained workspace returned invalid data")
    return payload


def read_retained_image(
    backend: RetainedChatBackend, relative: str, *, closed: Sequence[str] = ()
) -> dict[str, Any]:
    """Read one PNG, JPEG, GIF or WebP file, up to :data:`IMAGE_MAX_BYTES`.

    A file that is not one of those formats, by its bytes, answers no content.
    """
    return _read_whole(backend, relative, "images", closed)


def read_retained_bytes(
    backend: RetainedChatBackend, relative: str, *, closed: Sequence[str] = ()
) -> dict[str, Any]:
    """Read one file of any kind as base64, up to :data:`IMAGE_MAX_BYTES`."""
    return _read_whole(backend, relative, "bytes", closed)


def list_retained_images(
    backend: RetainedChatBackend, *, since: float, closed: Sequence[str] = ()
) -> dict[str, Any]:
    """The images under the artifacts directory modified at or after ``since``, newest first.

    ``since`` is a Unix time; ``truncated`` says a bound was reached.
    """
    payload = _run_program(
        backend,
        _IMAGES_PROGRAM,
        ARTIFACTS_RELATIVE,
        repr(float(since)),
        str(ARTIFACT_IMAGES_MAX),
        str(ARTIFACT_SCAN_MAX),
        *closed,
    )
    if payload is None or not isinstance(payload.get("images"), list):
        raise RetainedWorkspaceError(FAILED, "retained workspace returned invalid data")
    return payload


def write_retained_file(
    backend: RetainedChatBackend,
    relative: str,
    content: str,
    *,
    max_write_bytes: int,
    max_preview_bytes: int,
    max_directory_entries: int,
    closed: Sequence[str] = (),
    until: float | None = None,
) -> dict[str, Any]:
    """Replace one UTF-8 file's content; its owner, mode, attributes and other names stay.

    The new content goes into a file beside the old one, which then takes its name: a command that
    is killed, or a full disk (507), leaves the old file whole. The file is a new one to a program
    that watches or holds the old one, as after a save in most editors. It is written in place when
    it has another name (a hard link), or when nobody may make a file in its folder. Then it can be
    left partly written, and the error says so.

    The programs run as the sandbox's own user, which shares only a group with the agents. A file
    of one of them, or of the environment's scripts, is saved as the user it belongs to
    (:func:`_savers`), if that one may write it: only that user can make a file of its own.

    Nothing is written after ``until``, a monotonic time. The caller runs one save of a sandbox at a
    time: two that write one file in place would mix.
    """
    encoded = content.encode("utf-8")
    if len(encoded) > max_write_bytes:
        raise RetainedWorkspaceError(TOO_LARGE, "file exceeds the workspace write limit")
    until = time.monotonic() + SAVE_S if until is None else until
    _save(_Save(backend, relative, encoded, max_write_bytes, closed, until))
    try:
        return read_retained_file(
            backend,
            relative,
            max_preview_bytes=max_preview_bytes,
            max_directory_entries=max_directory_entries,
            closed=closed,
            timeout_s=max(_SETTLE_S, until - time.monotonic()),
        )
    except SandboxError as exc:
        if not _ended_early(exc):
            raise
        # The sandbox ended after the save, which is what this has to answer.
        shown = len(encoded) <= max_preview_bytes
        return {
            "path": relative,
            "kind": "file",
            "content": content if shown else None,
            "size": len(encoded),
            "truncated": not shown,
            "omitted_reason": None if shown else "too_large",
            "writable": shown,
            "source": "workspace",
        }


#: How long a save may take in all, from its request on: the control plane waits half a minute.
SAVE_S = 24.0
#: What a save needs at least to begin, and how much of its time is kept to find out how it ended.
_BEGIN_S = 8.0
_SETTLE_S = 4.0
_SAVE_TRIES = 3
#: What ends an agent's processes looks for them more than once.
_SAVE_AGAIN_S = 0.2
NOT_BEGUN = (
    "The sandbox was busy for too long, and the file was not saved. Wait a moment and save it "
    "again."
)
_CUT = "The save was interrupted, and the file was not changed. Save it again."
_CUT_IN_PLACE = (
    "The save was interrupted, and the file may be incomplete. Save it again before you close it."
)
_UNCONFIRMED = "The save was not confirmed. Open the file again to see whether it was saved."


class _Interrupted(Exception):
    """A save's command ended without its result, killed or cut off from its sandbox."""


def _ended_early(exc: SandboxError) -> bool:
    """Whether a command failed for no reason of its own, so that what it did is not known."""
    return type(exc) in (SandboxError, SandboxNotRunning) or (
        isinstance(exc, RetainedWorkspaceError) and exc.refusal is FAILED
    )


class _Save:
    """One save of a file, whose commands a Stop or a turn's end can kill."""

    def __init__(
        self,
        backend: RetainedChatBackend,
        relative: str,
        encoded: bytes,
        max_write_bytes: int,
        closed: Sequence[str],
        until: float,
    ) -> None:
        self._backend = backend
        self._encoded = encoded
        self._savers = _savers(backend)
        self._arguments = (relative, str(max_write_bytes), _listed(self._savers))
        self._closed = closed
        self.until = until
        self._temporary = self._only_over = ""
        #: The user whose command ran last: only that one can surely remove what it left.
        self._user: dict[str, int] = {}
        #: The file as the first command found it, once one said so.
        self.before = ""
        #: Whether a command began to change the file itself.
        self.in_place = False

    def _run(
        self, step: str, *, expected: str = "", timeout_s: float
    ) -> tuple[int, dict[str, Any]]:
        result = _execute(
            self._backend,
            _WRITE_PROGRAM,
            *self._arguments,
            expected,
            self._temporary,
            step,
            self._only_over,
            str(timeout_s),
            *self._closed,
            input_bytes=self._encoded,
            # A command that is late says so itself.
            timeout_s=timeout_s + 1,
            **self._user,
        )
        said: dict[str, Any] = {}
        with contextlib.suppress(ValueError):
            answer = load_guest_json(result.stdout.decode("utf-8") or "{}")
            said = answer if isinstance(answer, dict) else {}
        if step != "settle" and isinstance(said.get("state"), str):
            self.before = self.before or said["state"]
            self.in_place = said.get("in_place") is True
        if result.returncode in _KILLED:
            raise _Interrupted
        if result.returncode in (0, _BY_OWNER, _OUT_OF_REACH, _IN_PLACE):
            return result.returncode, said
        if result.returncode == _CHANGED:
            raise RetainedWorkspaceError(UNAVAILABLE, _UNCONFIRMED)
        if result.returncode == _TOO_LATE:
            raise RetainedWorkspaceError(UNAVAILABLE, _CUT)
        raise _error_from_result(result.returncode, result.stdout, result.stderr)

    def _write(self, step: str = "", *, expected: str = "") -> tuple[int, dict[str, Any]]:
        left = self.until - _SETTLE_S - time.monotonic()
        return self._run(step, expected=expected, timeout_s=max(1.0, left))

    def once(self) -> None:
        """Save as the sandbox's own user or, where it says so, as the file's.

        After a try that was killed, only over the file as that one found it.
        """
        self._temporary = f".cloud-agent-save-{secrets.token_hex(8)}"
        self._only_over = self.before
        self._user = {}
        expected = ""
        ended, said = self._write()
        if ended == _BY_OWNER:
            owner, file = said.get("owner"), said.get("file")
            if owner not in self._savers or not isinstance(file, str) or not file:
                raise RetainedWorkspaceError(FAILED, "retained workspace returned invalid data")
            expected = file
            self._user = {"user_uid": owner, "user_gid": self._backend.manager.backend.gid}
            ended, _ = self._write(expected=expected)
        if ended == _OUT_OF_REACH:
            self._user, expected = {}, ""
        if ended in (_OUT_OF_REACH, _IN_PLACE):
            ended, _ = self._write("in place", expected=expected)
        if ended:
            raise RetainedWorkspaceError(FAILED, "retained workspace operation failed")

    def settled(self) -> bool:
        """Whether the file has the new content; the error that is true of it otherwise.

        Removes what else the try left. False says that the file is as it was before the save.
        """
        for tried in range(_SAVE_TRIES):
            if tried == _SAVE_TRIES - 1:
                self._user = {}
            try:
                _, found = self._run("settle", timeout_s=_SETTLE_S)
                break
            except _Interrupted:
                time.sleep(_SAVE_AGAIN_S)
            except SandboxError as exc:
                raise RetainedWorkspaceError(UNAVAILABLE, _UNCONFIRMED) from exc
        else:
            raise RetainedWorkspaceError(UNAVAILABLE, _UNCONFIRMED)
        if found.get("saved") is True:
            return True
        # A try that said nothing had not looked at the file yet, so it changed nothing.
        self.before = self.before or str(found.get("state") or "")
        if found.get("state") != self.before:
            raise RetainedWorkspaceError(
                UNAVAILABLE, _CUT_IN_PLACE if self.in_place else _UNCONFIRMED
            )
        return False


def _save(save: _Save) -> None:
    """Save, again if the command was killed, and say what is true of the file if it fails."""
    for _ in range(_SAVE_TRIES):
        if save.until - time.monotonic() < _BEGIN_S:
            break
        try:
            save.once()
            return
        except _Interrupted:
            if save.settled():
                return
        except RetainedWorkspaceError:
            raise
        except SandboxNotRunning as exc:
            raise RetainedWorkspaceError(UNAVAILABLE, _UNCONFIRMED) from exc
        except SandboxError as exc:
            # Out of time. Without its temporary file the command cannot save any more.
            if save.settled():
                return
            raise RetainedWorkspaceError(UNAVAILABLE, _UNCONFIRMED) from exc
        time.sleep(_SAVE_AGAIN_S)
    raise RetainedWorkspaceError(UNAVAILABLE, _CUT if save.before else NOT_BEGUN)

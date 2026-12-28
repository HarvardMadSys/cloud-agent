"""Read the workspace as a tree of hashes, and compare two such trees."""

from __future__ import annotations

import enum
import errno
import hashlib
import math
import os
import queue
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, NamedTuple

from cloud_agent_host.workspace_history.guest_files import (
    MOVED,
    HistoryError,
    flush,
    open_beneath,
    split,
)
from cloud_agent_host.workspace_history.store import (
    DIRECTORY,
    FILE,
    LARGE,
    LEFT_OUT,
    LINK,
    Entry,
    Known,
    Listing,
    encode,
    hash_open,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.workspace_history.store import Store

#: Folders of installed packages and caches: large, and made again by a command. The ones a
#: temporary workspace ignores (``cloud_agent_shared.git.temporary_workspace``), and the platform's
#: own tool folder.
PACKAGES = frozenset(
    {
        "node_modules",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".cloud-agent-tools",
    }
)
#: Two writes this close together can leave the same time on a file.
_CLOCK_TICK_NS = 20_000_000
_SECOND_NS = 1_000_000_000
#: How often a file that changes while it is read is read again.
_READS = 3
_BATCH = 512


class LeftOut(enum.Enum):
    """Why something in the workspace is not in a point. A restore leaves it as it is."""

    PACKAGES = b"packages"
    UNREADABLE = b"unreadable"
    CHANGING = b"changing"
    SPECIAL = b"special"

    @property
    def entry(self) -> Entry:
        """How a folder's listing names it."""
        return Entry(LEFT_OUT, 0, self.value)


class Saving(enum.Enum):
    """What reading the workspace keeps of it."""

    #: Everything: a restore point can be made of it.
    COPY = enum.auto()
    #: The same, for files a restore is about to replace: large ones are linked, not copied.
    LINK = enum.auto()
    #: Nothing, and large files that seem changed are taken to be.
    LOOK = enum.auto()
    #: Nothing, but everything is read.
    CHECK = enum.auto()

    @property
    def keeps(self) -> bool:
        """Whether contents go into the store."""
        return self in (Saving.COPY, Saving.LINK)


class Limits(NamedTuple):
    """What one command may cost."""

    seconds: float = 3600.0
    entries: int = 1_000_000


class Change(NamedTuple):
    """A path that differs between two trees; ``None`` where a tree does not have it."""

    path: str
    old: Entry | None
    new: Entry | None

    @property
    def left_alone(self) -> bool:
        """Whether either tree left it out, so nobody knows what a restore would lose."""
        return LEFT_OUT in (self.old and self.old.kind, self.new and self.new.kind)


class _Found(NamedTuple):
    path: str
    seen: os.stat_result


class Workspace:
    """The folder being saved, and the time and threads one command may use on it."""

    def __init__(
        self, path: str, *, threads: int, limits: Limits, copied_at: int | None = None
    ) -> None:
        self.path = path
        #: Up to when this folder is an exact copy of the one the last capture read, if it is one.
        self.copied_at = copied_at
        self.root = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        self.threads = threads
        # Reading waits for the host more than scanning does. One thread is best on a local disk.
        self.readers = 1 if threads == 1 else threads * 2
        self.limits = limits
        self._deadline = time.monotonic() + limits.seconds

    def close(self) -> None:
        """Close the folder."""
        os.close(self.root)

    def take_time(self) -> None:
        """Let the command run on, now that stopping would do harm."""
        self._deadline = math.inf

    def require_time(self) -> None:
        """Raise ``timed_out`` once the command has used its time."""
        if time.monotonic() > self._deadline:
            raise HistoryError("timed_out", "the workspace took too long to read")

    def scan(self) -> dict[str, dict[str, os.stat_result | LeftOut]]:
        """Every folder's names with their metadata, several folders at once."""
        found: dict[str, dict[str, os.stat_result | LeftOut]] = {}
        waiting: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        waiting.put("")
        lock = threading.Lock()
        open_folders, entries = 1, 0
        failure: BaseException | None = None

        def work() -> None:
            nonlocal open_folders, entries, failure
            while (path := waiting.get()) is not None:
                listing: dict[str, os.stat_result | LeftOut] | LeftOut = {}
                try:
                    if failure is None:
                        self.require_time()
                        listing = self._list(path)
                except BaseException as exc:
                    failure = exc
                below = []
                with lock:
                    if isinstance(listing, LeftOut):
                        folder, name = split(path)
                        found[folder][name] = listing
                    else:
                        found[path] = listing
                        entries += len(listing)
                        if entries > self.limits.entries:
                            failure = HistoryError("too_large", "the workspace has too many files")
                        elif failure is None:
                            below = [
                                f"{path}/{name}" if path else name
                                for name, seen in listing.items()
                                if not isinstance(seen, LeftOut) and stat.S_ISDIR(seen.st_mode)
                            ]
                    open_folders += len(below) - 1
                    finished = open_folders == 0
                for item in below:
                    waiting.put(item)
                if finished:
                    for _ in range(self.threads):
                        waiting.put(None)

        workers = [threading.Thread(target=work, daemon=True) for _ in range(self.threads)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        if failure is not None:
            raise failure
        return found

    def _list(self, path: str) -> dict[str, os.stat_result | LeftOut] | LeftOut:
        try:
            folder = open_beneath(self.root, path, os.O_RDONLY | os.O_DIRECTORY)
        except OSError as exc:
            if not path:
                raise
            return _why_unopened(exc)
        listing: dict[str, os.stat_result | LeftOut] = {}
        try:
            with os.scandir(folder) as entries:
                for number, entry in enumerate(entries):
                    if number % 4096 == 4095:
                        self.require_time()
                        if number > self.limits.entries:
                            raise HistoryError("too_large", "the workspace has too many files")
                    try:
                        seen = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    listing[entry.name] = _left_out(entry.name, seen) or seen
        except PermissionError:
            return LeftOut.UNREADABLE
        finally:
            os.close(folder)
        return listing

    def read_small(self, path: str) -> tuple[Known, int, bytes] | LeftOut:
        """A small file's identity, mode and contents, all of one moment."""
        for _ in range(_READS):
            try:
                opened = open_beneath(self.root, path, os.O_RDONLY)
            except OSError as exc:
                return _why_unopened(exc)
            try:
                before = os.fstat(opened)
                if not stat.S_ISREG(before.st_mode) or before.st_size >= LARGE:
                    return LeftOut.CHANGING
                data = b""
                while len(data) <= before.st_size and (more := os.read(opened, LARGE + 1)):
                    data += more
                if len(data) == before.st_size and _same(before, os.fstat(opened)):
                    return _known(before, hashlib.sha256(data).digest()), before.st_mode, data
            finally:
                os.close(opened)
        return LeftOut.CHANGING


def _why_unopened(exc: OSError) -> LeftOut:
    if exc.errno in (errno.EACCES, errno.EPERM):
        return LeftOut.UNREADABLE
    # Gone, swapped for a link or for something else, or its path is too long to open.
    if exc.errno in (*MOVED, errno.ENXIO, errno.ENAMETOOLONG):
        return LeftOut.CHANGING
    raise exc


def _left_out(name: str, seen: os.stat_result) -> LeftOut | None:
    kind = stat.S_IFMT(seen.st_mode)
    if kind == stat.S_IFREG or kind == stat.S_IFLNK:
        return None
    if kind == stat.S_IFDIR:
        return LeftOut.PACKAGES if name in PACKAGES else None
    return LeftOut.SPECIAL


def _same(one: os.stat_result, other: os.stat_result) -> bool:
    return (one.st_ino, one.st_size, one.st_mtime_ns, one.st_ctime_ns) == (
        other.st_ino, other.st_size, other.st_mtime_ns, other.st_ctime_ns,
    )  # fmt: skip


def _known(seen: os.stat_result, content: bytes) -> Known:
    return Known(seen.st_ino, seen.st_size, seen.st_mtime_ns, seen.st_ctime_ns, 0, content)


def saved_mode(mode: int) -> int:
    """The permissions kept of a file.

    A restored file belongs to the sandbox user, so its owner's rights go to the group, which the
    agents are in. The setuid bits are dropped: with them, an agent's program would run as that user.
    """
    return (mode | (mode & 0o700) >> 3) & 0o777


class Reading:
    """One reading of the workspace: the hash of its whole tree, and what became known."""

    def __init__(
        self, store: Store, workspace: Workspace, saving: Saving, *, most_bytes: int | None = None
    ) -> None:
        self.store = store
        self.workspace = workspace
        self.saving = saving
        #: The most it may read; more is refused before anything is written.
        self.most_bytes = most_bytes
        self.files = 0
        self.read = 0
        self._known: dict[str, Known] = {}
        self._entries: dict[str, Entry] = {}

    def run(self) -> bytes:
        """Read what changed since the last capture; the hash of the whole tree."""
        flush(self.workspace.root)
        read_at = self.store.disk_time()
        found = self.workspace.scan()
        changed = self._recall(found, read_at)
        self.read = len(changed)
        if self.most_bytes is not None and self.most_bytes < sum(
            item.seen.st_size for item in changed
        ):
            raise HistoryError("too_large", "the workspace is larger than its history may be")
        try:
            self._read_small([item for item in changed if item.seen.st_size < LARGE], read_at)
            self._read_large([item for item in changed if item.seen.st_size >= LARGE], read_at)
        except HistoryError as exc:
            if exc.code == "timed_out" and self.saving is Saving.COPY:
                # What was read so far makes the next capture shorter.
                self.store.set_known_files(self._known)
                self.store.commit()
            raise
        root = self._hash_folders(found)
        if self.saving.keeps:
            self.store.set_known_files(self._known)
        return root

    def _recall(
        self, found: dict[str, dict[str, os.stat_result | LeftOut]], read_at: int
    ) -> list[_Found]:
        """Take the files whose times say they are unchanged as known; the others."""
        before = self.store.known_files()
        changed = []
        for folder, listing in found.items():
            for name, seen in listing.items():
                if isinstance(seen, LeftOut) or not stat.S_ISREG(seen.st_mode):
                    continue
                path = f"{folder}/{name}" if folder else name
                self.files += 1
                known = before.get(path)
                if (
                    known is not None
                    and known.changed == seen.st_ctime_ns
                    and known.modified == seen.st_mtime_ns
                    and known.size == seen.st_size
                    and known.inode == seen.st_ino
                    and known.changed < known.read_at - _CLOCK_TICK_NS
                ):
                    self._remember(path, known, seen.st_mode)
                elif known is not None and self._is_copy(known, seen):
                    copy = _known(seen, known.hash)._replace(read_at=read_at)
                    self._remember(path, copy, seen.st_mode)
                else:
                    changed.append(_Found(path, seen))
        return changed

    def _is_copy(self, known: Known, seen: os.stat_result) -> bool:
        """Whether a file is the copy of a known one, which only its inode and times tell apart.

        ``docker cp`` keeps the whole seconds of a file's time. A file changed after the copy has
        a later change time, which no program can set.
        """
        return (
            self.workspace.copied_at is not None
            and seen.st_ctime_ns <= self.workspace.copied_at
            and known.size == seen.st_size
            and known.modified // _SECOND_NS == seen.st_mtime_ns // _SECOND_NS
            and known.changed < known.read_at - _CLOCK_TICK_NS
        )

    def _remember(self, path: str, known: Known, mode: int) -> None:
        # No filesystem's own clock says such a time, but any agent can set it.
        if abs(known.modified) < 1 << 63:
            self._known[path] = known
        self._entries[path] = Entry(FILE, saved_mode(mode), known.hash)

    def _read_small(self, items: list[_Found], read_at: int) -> None:
        paths = [item.path for item in items]
        with ThreadPoolExecutor(self.workspace.readers) as pool:
            read: Callable[..., Iterator[tuple[Known, int, bytes] | LeftOut]] = (
                map if self.workspace.readers == 1 else pool.map
            )
            for start in range(0, len(paths), _BATCH):
                self.workspace.require_time()
                batch = paths[start : start + _BATCH]
                for path, result in zip(batch, read(self.workspace.read_small, batch), strict=True):
                    if isinstance(result, LeftOut):
                        self._entries[path] = result.entry
                        continue
                    known, mode, data = result
                    if self.saving.keeps:
                        self.store.put(known.hash, data)
                    self._remember(path, known._replace(read_at=read_at), mode)

    def _read_large(self, items: list[_Found], read_at: int) -> None:
        for path, seen in items:
            self.workspace.require_time()
            try:
                opened = open_beneath(self.workspace.root, path, os.O_RDONLY)
            except OSError as exc:
                self._entries[path] = _why_unopened(exc).entry
                continue
            try:
                if self.saving is Saving.LOOK:
                    self._entries[path] = Entry(FILE, saved_mode(seen.st_mode), os.urandom(32))
                else:
                    self._read_large_file(path, opened, read_at)
            finally:
                os.close(opened)

    def _read_large_file(self, path: str, opened: int, read_at: int) -> None:
        for _ in range(_READS):
            before = os.fstat(opened)
            if not stat.S_ISREG(before.st_mode):
                break
            if self.saving is Saving.CHECK:
                content, size = hash_open(opened, self.workspace.require_time)
            else:
                link = f"/proc/self/fd/{self.workspace.root}/{path}"
                content, size = self.store.put_large(
                    opened, link=link if self.saving is Saving.LINK else None
                )
            after = os.fstat(opened)
            # A link to it moves its change time; the contents were hashed after that.
            unchanged = self.saving is Saving.LINK or _same(before, after)
            if size == before.st_size and unchanged:
                known = _known(after, content)._replace(read_at=read_at)
                self._remember(path, known, before.st_mode)
                return
        self._entries[path] = LeftOut.CHANGING.entry

    def _hash_folders(self, found: dict[str, dict[str, os.stat_result | LeftOut]]) -> bytes:
        """Hash every folder, the deepest first, and keep the listings."""
        made: dict[bytes, Listing] = {}
        hashes: dict[str, bytes] = {}
        for folder in sorted(found, key=lambda path: path.count("/") + bool(path), reverse=True):
            listing: Listing = {}
            for name, seen in found[folder].items():
                path = f"{folder}/{name}" if folder else name
                if isinstance(seen, LeftOut):
                    listing[name] = seen.entry
                elif stat.S_ISDIR(seen.st_mode):
                    listing[name] = Entry(DIRECTORY, 0, hashes.pop(path))
                elif stat.S_ISLNK(seen.st_mode):
                    listing[name] = self._link(path)
                else:
                    listing[name] = self._entries[path]
            digest = hashlib.sha256(encode(listing)).digest()
            hashes[folder] = digest
            made[digest] = listing
        self.store.add_folders(made, save=self.saving.keeps)
        return hashes[""]

    def _link(self, path: str) -> Entry:
        folder, name = split(path)
        try:
            opened = open_beneath(self.workspace.root, folder, os.O_PATH | os.O_DIRECTORY)
            try:
                return Entry(LINK, 0, os.fsencode(os.readlink(name, dir_fd=opened)))
            finally:
                os.close(opened)
        except OSError:
            return LeftOut.CHANGING.entry


def compare(store: Store, old: bytes, new: bytes) -> list[Change]:
    """Every path that differs between two trees, a folder before what it holds.

    Below something either tree left out nothing is known, so nothing is listed.
    """
    changes: list[Change] = []
    waiting: list[tuple[str, bytes | None, bytes | None]] = [("", old, new)]
    while waiting:
        folder, old_hash, new_hash = waiting.pop()
        if old_hash == new_hash:
            continue
        before = store.folder(old_hash) if old_hash else {}
        after = store.folder(new_hash) if new_hash else {}
        for name in before.keys() | after.keys():
            one, other = before.get(name), after.get(name)
            if one == other:
                continue
            path = f"{folder}/{name}" if folder else name
            old_folder = one.value if one and one.kind == DIRECTORY else None
            new_folder = other.value if other and other.kind == DIRECTORY else None
            change = Change(path, one, other)
            if not (old_folder and new_folder):
                changes.append(change)
            if (old_folder or new_folder) and not change.left_alone:
                waiting.append((path, old_folder, new_folder))
    return changes

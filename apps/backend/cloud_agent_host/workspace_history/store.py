"""What the history keeps: file contents, folders and restore points, in one SQLite database.

Contents of :data:`LARGE` bytes and more are files of their own, named by hash. Everything a command
changes is one transaction, so a program killed at any moment leaves the points it found.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import os
import secrets
import shutil
import sqlite3
import stat
import struct
import time
from array import array
from typing import TYPE_CHECKING, NamedTuple

from cloud_agent_host.workspace_history.guest_files import HistoryError, flush

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator

#: From this size on, contents are a file of their own.
LARGE = 256 * 1024
#: Raised whenever the layout changes: an older store is discarded, not migrated.
_VERSION = 1
#: What a restore leaves free beside the size of the list of known files, to record its end with.
_ROOM_TO_END = 1024 * 1024
#: Freed when a restore starts, so that saving the present state has room on a full disk.
_RESERVE_BYTES = 16 * 1024 * 1024
_CHUNK = 1024 * 1024
_BLOCK = 4096
_NO_COPY = {errno.EXDEV, errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, errno.EPERM}
#: The contents that are files the workspace had, by their hash.
_LINKED = "linked"
#: The most one request to the filesystem copies, so that the time is looked at between them.
_HOST_CHUNK = 64 * 1024 * 1024
_FULL = {errno.ENOSPC, errno.EDQUOT}

FILE, DIRECTORY, LINK, LEFT_OUT = b"f", b"d", b"l", b"x"
_ENTRY = struct.Struct(">cHHH")

_SCHEMA = """
create table content(hash blob primary key, size integer not null, data blob);
-- Adding up the sizes would otherwise read every content.
create index content_size on content(size);
create table folder(hash blob primary key, listing blob not null);
create table point(id text primary key, seq integer unique not null, root blob not null,
                   made_at real not null);
create table state(name text primary key, value blob not null);
"""


class Entry(NamedTuple):
    """One name in a folder. ``value`` is a hash, a link's target or why it was left out."""

    kind: bytes
    mode: int
    value: bytes


Listing = dict[str, Entry]


class Known(NamedTuple):
    """A file's contents as last read, and the times that tell whether they still are."""

    inode: int
    size: int
    modified: int
    changed: int
    read_at: int
    hash: bytes


class Unshared(NamedTuple):
    """The contents that :meth:`Store.unshare` had to forget."""

    #: For want of room. A file of the workspace has them.
    given: set[bytes]
    #: Because something wrote to them after they were linked. Nothing has them any more.
    lost: set[bytes]


class Point(NamedTuple):
    """A restore point."""

    id: str
    root: bytes


def encode(listing: Listing) -> bytes:
    """``listing`` as stored: equal folders give equal bytes."""
    parts = []
    for name, entry in sorted((os.fsencode(name), entry) for name, entry in listing.items()):
        parts += [
            _ENTRY.pack(entry.kind, entry.mode, len(name), len(entry.value)),
            name,
            entry.value,
        ]
    return b"".join(parts)


def decode(data: bytes) -> Listing:
    """The listing :func:`encode` made ``data`` from."""
    listing: Listing = {}
    at = 0
    while at < len(data):
        kind, mode, name_size, value_size = _ENTRY.unpack_from(data, at)
        at += _ENTRY.size
        name = data[at : at + name_size]
        at += name_size
        listing[os.fsdecode(name)] = Entry(kind, mode, data[at : at + value_size])
        at += value_size
    return listing


@contextlib.contextmanager
def _database_errors() -> Iterator[None]:
    """Turn SQLite's own failures into the ones the host knows."""
    try:
        yield
    except sqlite3.DatabaseError as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise HistoryError("damaged", "the history's database is damaged") from exc
        if code == sqlite3.SQLITE_FULL:
            raise HistoryError("no_space", "the disk has no room for the history") from exc
        raise HistoryError("failed", "the history's database failed") from exc


class Store:
    """The history of one workspace, held by one program at a time."""

    def __init__(self, path: str, *, spend_reserve: bool = False) -> None:
        self.path = path
        self._folders: dict[bytes, Listing] = {}
        self._unflushed = False
        self._damaged: set[bytes] = set()
        #: Whether a restore that is not over may have replaced files of the workspace.
        self.replacing = False
        self._room = self._room_to_end = self._room_for_folders = 0
        #: Called while a large file is read; it raises once the command is out of time.
        self.require_time: Callable[[], None] = lambda: None
        os.makedirs(path, mode=0o700, exist_ok=True)
        found = os.lstat(path)
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.geteuid() or found.st_mode & 0o077:
            raise HistoryError("unsupported", "the history's folder is not private")
        self._lock = os.open(f"{path}/lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self._lock)
            raise HistoryError("busy", "another history command is running") from None
        self.staging = f"{path}/staging"
        try:
            for name in ("large", "staging"):
                os.makedirs(f"{path}/{name}", mode=0o700, exist_ok=True)
            self.clear_staging()
            if spend_reserve:
                # On a disk that is quite full, not even the database opens.
                self.free_reserve()
            with _database_errors():
                self._database = self._open_database()
        except BaseException:
            os.close(self._lock)
            raise

    def _open_database(self) -> sqlite3.Connection:
        database = sqlite3.connect(f"{self.path}/db", isolation_level=None)
        try:
            # Large pages and no write-ahead log: on Kata each write is a round trip to the host.
            for setting in (
                "page_size=32768",
                "auto_vacuum=incremental",
                "locking_mode=exclusive",
                "journal_mode=truncate",
                "synchronous=full",
                "cache_size=-65536",
            ):
                database.execute(f"pragma {setting}")
            version = database.execute("pragma user_version").fetchone()[0]
            if version not in (0, _VERSION):
                raise HistoryError("damaged", "the history was written by another version")
            if version == 0:
                database.executescript(f"begin; {_SCHEMA} pragma user_version={_VERSION}; commit;")
            database.execute("begin immediate")
        except BaseException:
            database.close()
            raise
        return database

    def close(self) -> None:
        """Drop what was not committed and let the next program in."""
        with contextlib.suppress(sqlite3.Error):
            self._database.execute("rollback")
        self._database.close()
        os.close(self._lock)

    def commit(self) -> None:
        """Keep everything so far, and go on."""
        if self._unflushed:
            # The database reaches the disk by itself; the files its rows speak of do not.
            flush(self._lock)
            self._unflushed = False
        with _database_errors():
            self._database.execute("commit")
            self._database.execute("begin immediate")

    def rollback(self) -> None:
        """Drop everything since the last commit, but for the contents found damaged."""
        # First, for the room: a full disk may be why.
        self.clear_staging()
        with _database_errors():
            # A commit that failed may have rolled back by itself.
            if self._database.in_transaction:
                self._database.execute("rollback")
            self._database.execute("begin immediate")
        # No row that is left speaks of the files written since.
        self._unflushed = False
        self._folders.clear()
        if self._damaged:
            self._drop(self._damaged)
        self.commit()
        self.sweep()

    def _one(self, query: str, *values: object) -> tuple | None:  # type: ignore[type-arg]
        with _database_errors():
            return self._database.execute(query, values).fetchone()

    def _run(self, query: str, rows: Iterable[tuple]) -> None:  # type: ignore[type-arg]
        with _database_errors():
            self._database.executemany(query, rows)

    # --- contents ---

    def has(self, content: bytes) -> bool:
        """Whether contents of this hash are kept."""
        return self._one("select 1 from content where hash=?", content) is not None

    def put(self, content: bytes, data: bytes) -> None:
        """Keep small contents."""
        self._run("insert or ignore into content values(?,?,?)", [(content, len(data), data)])

    def _large(self, content: bytes) -> str:
        return f"{self.path}/large/{content.hex()}"

    def large_contents(self) -> set[bytes]:
        """The hashes of the contents that are files of their own."""
        return {bytes.fromhex(name) for name in os.listdir(f"{self.path}/large")}

    def put_large(self, source: int, *, link: str | None = None) -> tuple[bytes, int]:
        """Keep the contents of the open file ``source``; its hash and size.

        With ``link``, a path of that file, it is linked and takes no room. That is only right
        for a file about to leave the workspace, since whoever has it open could still change it.
        """
        temporary = f"{self.staging}/incoming"
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        linked = link is not None and _linked(link, source, temporary)
        if not linked:
            try:
                self._copy(source, temporary, os.fstat(source).st_size)
            except OSError as exc:
                if exc.errno not in _FULL:
                    raise
                # What is kept already needs no room.
                content, size = hash_open(source, self.require_time)
                if not self.has(content):
                    raise
                return content, size
        content, size = self._hash_file(temporary)
        if self.has(content):
            os.unlink(temporary)
        else:
            os.rename(temporary, self._large(content))
            self._unflushed = True
            self._run("insert into content values(?,?,null)", [(content, size)])
            if linked:
                self.set_state(_LINKED, (self.state(_LINKED) or b"") + content)
        return content, size

    def write_out(self, content: bytes, target: str, *, may_lend: bool) -> bool:
        """Make ``target`` a file of these contents; whether it is the store's own file.

        That happens on a full disk, with ``may_lend``; :meth:`unshare` has to follow. Raises ``damaged`` when the
        contents are missing or not what they were, and forgets them, so that the next capture
        that meets them keeps them again.
        """
        try:
            return self._write_out(content, target, may_lend)
        except HistoryError as exc:
            if exc.code == "damaged":
                self._damaged.add(content)
                self._drop({content})
            raise

    def _write_out(self, content: bytes, target: str, may_lend: bool) -> bool:
        row = self._one("select data from content where hash=?", content)
        if row is None:
            raise HistoryError("damaged", "contents of a restore point are missing")
        if row[0] is not None:
            if hashlib.sha256(row[0]).digest() != content:
                raise HistoryError("damaged", "contents of a restore point have changed")
            self.claim(len(row[0]))
            with open(target, "xb") as out:
                out.write(row[0])
            return False
        lent = False
        try:
            source = os.open(self._large(content), os.O_RDONLY | os.O_CLOEXEC)
        except FileNotFoundError:
            raise HistoryError("damaged", "contents of a restore point are missing") from None
        try:
            size = os.fstat(source).st_size
            if may_lend or not self.replacing:
                self._keep_room(size)
            self._copy(source, target, size)
        except OSError as exc:
            if exc.errno not in _FULL or not may_lend:
                raise
            os.link(self._large(content), target)
            lent = True
        finally:
            os.close(source)
        if self._hash_file(target)[0] != content:
            raise HistoryError("damaged", "contents of a restore point have changed")
        return lent

    def _drop(self, contents: set[bytes]) -> None:
        self._run("delete from content where hash=?", [(content,) for content in contents])
        self._keep_known(lambda content: content not in contents)

    def claim(self, size: int) -> None:
        """Fail if a restore should not begin, because ``size`` more bytes leave it too little room.

        Once it has begun it takes all there is: giving up would leave a mix.
        """
        if not self.replacing:
            self._keep_room(size)

    def expect_folders(self, count: int) -> None:
        """Keep room for the folders the restore makes once it has begun."""
        self._room_for_folders = count * _BLOCK

    def _keep_room(self, size: int) -> None:
        """Fail as a full disk does if ``size`` more bytes would leave too little to go on with.

        A restore that filled the disk with its files could not say that it had ended.
        """
        if not self._room_to_end:
            known = self._one("select length(value) from state where name='known'")
            self._room_to_end = _ROOM_TO_END + (known[0] if known else 0)
        # A file takes whole blocks, and one for itself.
        size += 2 * _BLOCK
        least = self._room_to_end + self._room_for_folders
        if self._room - size < least:
            # What was free when last asked, less what was claimed since, is too little: ask again.
            disk = os.statvfs(self.path)
            self._room = disk.f_bavail * disk.f_frsize
        self._room -= size
        if self._room < least:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    def unshare(self) -> Unshared:
        """Stop sharing files with the workspace.

        A linked file has to be copied even once it left the workspace: a program that has it open
        writes to it still. On a full disk it stays as it is, unless the workspace has it too.
        """
        linked = self._linked_contents()
        still_linked = b""
        given: set[bytes] = set()
        lost: set[bytes] = set()
        for name in os.listdir(f"{self.path}/large"):
            path, copy = f"{self.path}/large/{name}", f"{self.staging}/copy"
            content = bytes.fromhex(name)
            shared = os.lstat(path).st_nlink > 1
            if not shared and content not in linked:
                continue
            source = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
            try:
                size = os.fstat(source).st_size
                self._keep_room(size)
                self._copy(source, copy, size)
            except OSError as exc:
                if exc.errno not in _FULL:
                    raise
                if shared:
                    given.add(content)
                else:
                    still_linked += content
                continue
            finally:
                os.close(source)
            if self._hash_file(copy)[0] == content:
                os.rename(copy, path)
                self._unflushed = True
            else:
                os.unlink(copy)
                lost.add(content)
        if given or lost:
            self._drop(given | lost)
        self.set_state(_LINKED, still_linked or None)
        self.commit()
        for content in given | lost:
            os.unlink(self._large(content))
        return Unshared(given, lost)

    def _linked_contents(self) -> set[bytes]:
        data = self.state(_LINKED) or b""
        return {data[at : at + 32] for at in range(0, len(data), 32)}

    def _copy(self, source: int, target: str, size: int) -> None:
        """Copy the first ``size`` bytes of the open file ``source`` to the new file ``target``.

        No more than that: whoever writes to it could otherwise keep the copy going for ever. A
        copy that fails leaves no file.
        """
        out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        try:
            try:
                self._copy_on_host(source, out, size)
            except _NoHostCopy:
                self._copy_through(source, out, size)
        except BaseException:
            os.unlink(target)
            raise
        finally:
            os.close(out)

    def _copy_on_host(self, source: int, out: int, size: int) -> None:
        """Have the filesystem copy, which on Kata keeps the bytes on the host."""
        if not hasattr(os, "copy_file_range"):
            raise _NoHostCopy
        at = 0
        try:
            while at < size and (
                copied := os.copy_file_range(source, out, min(size - at, _HOST_CHUNK), at, at)
            ):
                self.require_time()
                at += copied
        except OSError as exc:
            if exc.errno in _NO_COPY:
                raise _NoHostCopy from exc
            raise

    def _copy_through(self, source: int, out: int, size: int) -> None:
        at = 0
        while at < size and (data := os.pread(source, min(_CHUNK, size - at), at)):
            self.require_time()
            view = memoryview(data)
            while view:
                written = os.pwrite(out, view, at)
                view = view[written:]
                at += written

    def _hash_file(self, path: str) -> tuple[bytes, int]:
        opened = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        try:
            return hash_open(opened, self.require_time)
        finally:
            os.close(opened)

    # --- folders ---

    def folder(self, digest: bytes) -> Listing:
        """The folder of this hash."""
        if digest not in self._folders:
            row = self._one("select listing from folder where hash=?", digest)
            if row is None or hashlib.sha256(row[0]).digest() != digest:
                raise HistoryError("damaged", "a folder of a restore point is missing")
            self._folders[digest] = decode(row[0])
        return self._folders[digest]

    def add_folders(self, folders: dict[bytes, Listing], *, save: bool) -> None:
        """Make folders known to this program, and with ``save`` to later ones."""
        self._folders.update(folders)
        if save:
            rows = ((digest, encode(listing)) for digest, listing in folders.items())
            self._run("insert or ignore into folder values(?,?)", rows)

    # --- points ---

    def add_point(self, root: bytes) -> Point:
        """Make a restore point of the state ``root``."""
        point = Point(secrets.token_hex(8), root)
        self._run(
            "insert into point values(?, (select coalesce(max(seq),0)+1 from point), ?, ?)",
            [(point.id, root, time.time())],
        )
        return point

    def point(self, point_id: str) -> Point:
        """The restore point ``point_id``; raises ``unknown_point`` once it is gone."""
        row = self._one("select id, root from point where id=?", point_id)
        if row is None:
            raise HistoryError("unknown_point", "this restore point is no longer kept")
        return Point(*row)

    def points(self) -> list[Point]:
        """Every restore point, oldest first."""
        with _database_errors():
            rows = self._database.execute("select id, root from point order by seq").fetchall()
        return [Point(*row) for row in rows]

    def leave_out(self, point_id: str, lost: set[bytes], reason: Entry) -> None:
        """Have a point name ``reason`` where it had ``lost`` contents, so the rest is of use."""

        def without(digest: bytes) -> bytes:
            listing = {
                name: Entry(DIRECTORY, 0, without(entry.value))
                if entry.kind == DIRECTORY
                else (reason if entry.kind == FILE and entry.value in lost else entry)
                for name, entry in self.folder(digest).items()
            }
            new = hashlib.sha256(encode(listing)).digest()
            self.add_folders({new: listing}, save=True)
            return new

        root = without(self.point(point_id).root)
        self._run("update point set root=? where id=?", [(root, point_id)])

    def forget(self, point_ids: Iterable[str]) -> None:
        """Drop restore points, and at the next :meth:`collect` what only they used."""
        self._run("delete from point where id=?", ((point_id,) for point_id in point_ids))

    # --- state ---

    def state(self, name: str) -> bytes | None:
        """A single remembered value."""
        row = self._one("select value from state where name=?", name)
        return None if row is None else row[0]

    def set_state(self, name: str, value: bytes | None) -> None:
        """Remember a value, or forget it."""
        self._run("delete from state where name=?", [(name,)])
        if value is not None:
            self._run("insert into state values(?,?)", [(name, value)])

    def known_files(self) -> dict[str, Known]:
        """What the last capture read. A cache: losing it costs time only."""
        data = self.state("known")
        if data is None:
            return {}
        (count,) = struct.unpack_from(">Q", data)
        numbers, inodes = array("q"), array("Q")
        at = 8 + count * 32
        numbers.frombytes(data[8:at])
        inodes.frombytes(data[at : at + count * 8])
        at += count * 8
        hashes, at = data[at : at + count * 32], at + count * 32
        paths = os.fsdecode(data[at:]).split("\0") if count else []
        return {
            path: Known(
                inode=inodes[i],
                size=numbers[i * 4],
                modified=numbers[i * 4 + 1],
                changed=numbers[i * 4 + 2],
                read_at=numbers[i * 4 + 3],
                hash=hashes[i * 32 : i * 32 + 32],
            )
            for i, path in enumerate(paths)
        }

    def set_known_files(self, known: dict[str, Known]) -> None:
        """Remember what a capture read."""
        numbers, inodes = array("q"), array("Q")
        for item in known.values():
            numbers.extend(item[1:5])
            inodes.append(item.inode)
        self.set_state(
            "known",
            b"".join(
                (
                    struct.pack(">Q", len(known)),
                    numbers.tobytes(),
                    inodes.tobytes(),
                    b"".join(item.hash for item in known.values()),
                    os.fsencode("\0".join(known)),
                )
            ),
        )

    def _keep_known(self, kept: Callable[[bytes], bool]) -> None:
        """Forget files whose contents are not kept any more, so the next capture reads them."""
        before = self.known_files()
        after = {path: known for path, known in before.items() if kept(known.hash)}
        if len(after) != len(before):
            self.set_known_files(after)

    # --- room ---

    def size(self) -> int:
        """The bytes of all contents kept."""
        row = self._one("select coalesce(sum(size),0) from content")
        return int(row[0]) if row else 0

    def trim(self, *, most_points: int, most_bytes: int, keep: str | None = None) -> bool:
        """Drop points beyond the limits; false if the newest is too large by itself.

        The oldest go first, except that a point too large to stay beside the newest goes before
        them: they would all go for its sake, and then it as well.

        A quarter more points than the limit are let pass, so that not every capture has to look
        for contents nothing uses. The point ``keep`` stays and is not counted: it costs no other
        point its place, and the history may exceed the limit by that one.
        """
        points = self.points()
        dropped = len(points) - most_points if len(points) > most_points * 5 // 4 else 0
        if self.size() > most_bytes and self._size_of(points[-1:]) > most_bytes:
            return False
        too_large: set[str] | None = None
        while True:
            if dropped or too_large:
                gone = {point.id for point in points[:dropped]} | (too_large or set())
                self.forget(gone - {keep})
                self.collect()
            if self.size() <= most_bytes:
                return True
            if keep is not None:
                counted = [point for point in self.points() if point.id != keep]
                if self._size_of(counted) <= most_bytes:
                    return True
            if too_large is None:
                too_large = self._too_large(points[dropped:-1], points[-1], most_bytes)
                if too_large:
                    continue
            dropped += 1

    def _too_large(self, points: list[Point], newest: Point, most_bytes: int) -> set[str]:
        """Those of ``points`` that would exceed ``most_bytes`` with only the ``newest`` beside."""
        with _database_errors():
            sizes = dict(self._database.execute("select hash, size from content").fetchall())
        folders, contents = self._used_by([newest])
        room = most_bytes - sum(sizes.get(content, 0) for content in contents)
        return {
            point.id
            for point in points
            if sum(
                sizes.get(content, 0)
                for content in self._used_by([point], beside=folders)[1] - contents
            )
            > room
        }

    def _size_of(self, points: Iterable[Point]) -> int:
        _, contents = self._used_by(points)
        with _database_errors():
            rows = self._database.execute("select hash, size from content").fetchall()
        return sum(size for content, size in rows if content in contents)

    def _used_by(
        self, points: Iterable[Point], beside: Collection[bytes] = ()
    ) -> tuple[set[bytes], set[bytes]]:
        """The folders and the contents that ``points`` need, without the folders ``beside``."""
        folders: set[bytes] = set()
        contents: set[bytes] = set()
        waiting = [point.root for point in points]
        while waiting:
            digest = waiting.pop()
            if digest in folders or digest in beside:
                continue
            folders.add(digest)
            for entry in self.folder(digest).values():
                if entry.kind == DIRECTORY:
                    waiting.append(entry.value)
                elif entry.kind == FILE:
                    contents.add(entry.value)
        return folders, contents

    def contents_of(self, root: bytes) -> set[bytes]:
        """The contents of the files in the tree ``root``."""
        return self._used_by([Point("", root)])[1]

    def collect(self) -> None:
        """Delete contents and folders that no point uses, and give their room back."""
        folders, contents = self._used_by(self.points())
        with _database_errors():
            run = self._database.execute
            unused = [row for row in run("select hash from folder") if row[0] not in folders]
            gone = [row for row in run("select hash from content") if row[0] not in contents]
        self._run("delete from folder where hash=?", unused)
        self._run("delete from content where hash=?", gone)
        self._keep_known(contents.__contains__)
        self.commit()
        # After the commit: a file without a row is only room to free, a row without one is damage.
        self.sweep()
        with _database_errors():
            self._database.execute("commit")
            self._database.execute("pragma incremental_vacuum").fetchall()
            self._database.execute("begin immediate")

    def sweep(self) -> None:
        """Delete the files of contents that no row speaks of."""
        with _database_errors():
            rows = self._database.execute("select hash from content where data is null").fetchall()
        kept = {row[0].hex() for row in rows}
        for name in os.listdir(f"{self.path}/large"):
            if name not in kept:
                os.unlink(f"{self.path}/large/{name}")

    def clear_staging(self) -> None:
        """Remove what a killed program left half made."""
        for name in os.listdir(self.staging):
            os.unlink(f"{self.staging}/{name}")

    def fill_reserve(self) -> None:
        """Set room aside for the next restore, if the disk has plenty."""
        reserve = f"{self.path}/reserve"
        disk = os.statvfs(self.path)
        if disk.f_bavail * disk.f_frsize < 8 * _RESERVE_BYTES or os.path.exists(reserve):
            return
        with open(f"{self.staging}/reserve", "xb") as out:
            for _ in range(_RESERVE_BYTES // _CHUNK):
                out.write(bytes(_CHUNK))
        os.rename(f"{self.staging}/reserve", reserve)

    def free_reserve(self) -> None:
        """Give the room set aside to the restore that needs it."""
        with contextlib.suppress(FileNotFoundError):
            os.unlink(f"{self.path}/reserve")

    def disk_time(self) -> int:
        """Now, by the clock that stamps files. Under Kata it is the host's, not the guest's."""
        path = f"{self.staging}/clock"
        with open(path, "wb") as out:
            out.write(b"x")
        now = os.stat(path).st_ctime_ns
        os.unlink(path)
        return now


def discard(path: str) -> None:
    """Delete a store that cannot be read, so that the next one starts empty."""
    shutil.rmtree(path)


def _linked(path: str, source: int, target: str) -> bool:
    """Link ``path`` as ``target``, if that is still the open file ``source``."""
    try:
        os.link(path, target, follow_symlinks=False)
    except OSError:
        # Not every file may be linked, one its owner alone can write for example.
        return False
    if os.path.samestat(os.lstat(target), os.fstat(source)):
        return True
    os.unlink(target)
    return False


class _NoHostCopy(Exception):
    """The filesystem cannot copy between two files by itself."""


def hash_open(opened: int, require_time: Callable[[], None]) -> tuple[bytes, int]:
    """The hash and length of an open file, reading no more than it holds now."""
    digest = hashlib.sha256()
    at, size = 0, os.fstat(opened).st_size
    while at < size and (data := os.pread(opened, min(_CHUNK, size - at), at)):
        require_time()
        digest.update(data)
        at += len(data)
    return digest.digest(), at

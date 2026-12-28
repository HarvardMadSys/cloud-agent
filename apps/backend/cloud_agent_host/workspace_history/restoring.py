"""Make the workspace equal to a restore point, replacing only what differs.

Everything that can fail for want of room, rights or contents is done first, in the store's staging
folder. From then on the store says which point the workspace is on its way to, so a program that
is killed half way is finished by the next one.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent_host.workspace_history import ended
from cloud_agent_host.workspace_history.ended import Ended, applicable, describe, named
from cloud_agent_host.workspace_history.guest_files import (
    MOVED,
    HistoryError,
    flush,
    open_beneath,
    split,
)
from cloud_agent_host.workspace_history.store import DIRECTORY, FILE, Unshared
from cloud_agent_host.workspace_history.tree import (
    Change,
    LeftOut,
    Limits,
    Reading,
    Saving,
    Workspace,
    compare,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.workspace_history.store import Store

#: A program nobody paused may write during a restore. How often it is made up for.
_ROUNDS = 3
_BATCH = 512
_PENDING = "pending"


class Restored(NamedTuple):
    """What a restore did."""

    #: The point that puts back what the restore replaced.
    before: str
    #: A point of the workspace as it is now; ``None`` when there was no room to make one.
    now: str | None
    #: How many files it changed, and some of their paths (:func:`.ended.describe`).
    changes: dict[str, Any]
    #: Paths that could not be made equal, because something kept writing them.
    unequal: list[str]
    #: Paths whose replaced contents ``before`` lacks, because something wrote to them meanwhile.
    unkept: list[str]
    #: A repeated request found this restore done. The workspace may have changed since.
    repeated: bool = False


class Interrupted(NamedTuple):
    """A restore that was cut short and not finished, since the workspace was used after it."""

    before: str


class _Goal(NamedTuple):
    """A restore, as the store remembers it: what was asked for and when, and the point before it."""

    target: bytes
    before: str
    request_id: str
    asked_at: int = 0

    def encode(self) -> bytes:
        return self.target + f"{self.before} {self.request_id} {self.asked_at}".encode()

    @classmethod
    def decode(cls, data: bytes) -> _Goal:
        # An earlier version of this program did not store the time.
        before, request_id, *asked_at = data[32:].decode().split(" ")
        return cls(data[:32], before, request_id, *map(int, asked_at))


class _Staged(NamedTuple):
    path: str
    file: str


def restore(
    store: Store,
    workspace: Workspace,
    point_id: str,
    request_id: str = "",
    *,
    asked_at: int = 0,
    container_id: str = "",
) -> Restored:
    """Save the present state as a point, then make the workspace equal to ``point_id``.

    Refused when a run or a restore asked for after ``asked_at`` came first, as a request may that
    was held up on its way.

    A ``request_id`` that names an earlier restore is answered with what that one did. If it was
    given up half way, that is its answer: done anew, its point before would be of the mix.
    """
    if (earlier := ended.find(store, request_id)) is not None:
        if not earlier.halted:
            return Restored(
                earlier.before, earlier.now, earlier.changes, earlier.unequal, earlier.unkept, True
            )
        if ended.is_kept(store, earlier.before):
            raise HistoryError(
                "unfinished_restore", "the restore was given up half way", before=earlier.before
            )
    if asked_at:
        if asked_at <= ended.heard(store).until:
            raise HistoryError("outdated", "the files were used since this was asked for")
        ended.hear(store, asked_at - 1, container_id)
    target = store.point(point_id).root
    present = Reading(store, workspace, Saving.LINK).run()
    before = store.add_point(present).id
    try:
        return _reach(store, workspace, present, _Goal(target, before, request_id, asked_at))
    except Exception as exc:
        if not store.replacing:
            # The point before it may share files with the workspace, so it goes too, unless the
            # commit that failed did save the restore: then the next command finishes it.
            store.rollback()
            if store.state(_PENDING) is None:
                raise
        raise HistoryError(
            "unfinished_restore", f"the restore stopped half way: {exc}", before=before
        ) from exc


def finish_pending(
    store: Store, workspace: Workspace, request_id: str = ""
) -> Restored | Interrupted | None:
    """Finish the restore a killed program left half done, if there is one.

    Only if nothing used the workspace since: a run may have gone ahead without its restore point,
    and finishing would undo its work. One that cannot be finished fails this command, and so does
    one that is the very restore this command was asked for by ``request_id``: done anew, its point
    before would be of the mix.
    """
    pending = store.state(_PENDING)
    if pending is None:
        return None
    goal = _Goal.decode(pending)
    own = bool(request_id) and goal.request_id == request_id
    # Some files are replaced already, so whatever room there is goes into the rest.
    store.replacing = True
    store.free_reserve()
    # With time of its own: what the command may take is not meant for this.
    unhurried = Workspace(workspace.path, threads=workspace.threads, limits=Limits())
    store.require_time = unhurried.require_time
    try:
        present = Reading(store, unhurried, Saving.COPY).run()
        if _used_since(store, present, goal):
            if own:
                raise HistoryError("used", "the workspace was used since")
            there = store.contents_of(present)
            store.rollback()
            _give_up(store, goal, there)
            return Interrupted(goal.before)
        return _reach(store, unhurried, present, goal)
    except (HistoryError, OSError) as exc:
        # Trying again would fail every later command the same way.
        store.rollback()
        _give_up(store, goal)
        raise HistoryError(
            "unfinished_restore" if own else "earlier_restore",
            f"an interrupted restore could not be finished: {exc}",
            path=exc.path if isinstance(exc, HistoryError) else None,
            before=goal.before,
        ) from exc
    finally:
        store.replacing = False
        store.require_time = workspace.require_time
        unhurried.close()


def _give_up(store: Store, goal: _Goal, there: set[bytes] | None = None) -> None:
    _end_sharing(store, goal, there)
    store.set_state(_PENDING, None)
    ended.remember(store, Ended(goal.request_id, goal.before, halted=True, asked_at=goal.asked_at))
    store.commit()


def _end_sharing(store: Store, goal: _Goal, there: set[bytes] | None) -> Unshared:
    """Have the store's files be its own, and the point before the restore name none it lacks.

    ``lost`` are those it lacks for good. The others that it gave to the workspace are saved again
    when a capture reads them, if they are ``there``: among what the last reading of it found. A
    package folder, which is not read, may hold others.
    """
    given, lost = store.unshare()
    if there is not None:
        lost |= given - there
    if lost:
        store.leave_out(goal.before, lost, LeftOut.CHANGING.entry)
    return Unshared(given, lost)


def _used_since(store: Store, present: bytes, goal: _Goal) -> bool:
    """Whether a path is neither as it was before the restore nor as the restore makes it.

    One that is missing does not count: the restore deletes a file before it puts a folder there.
    """
    before = store.point(goal.before).root
    changed = {
        change.path: change.new
        for change in compare(store, before, present)
        if change.new is not None and not change.left_alone
    }
    return any(
        change.path in changed and not change.left_alone
        for change in compare(store, present, goal.target)
    )


def _reach(store: Store, workspace: Workspace, present: bytes, goal: _Goal) -> Restored:
    """Apply what differs until nothing does."""
    done = compare(store, store.point(goal.before).root, goal.target)
    unequal: list[str] = []
    lent = False
    for _ in range(_ROUNDS):
        changes = applicable(compare(store, present, goal.target))
        if not changes:
            break
        with _writable_folders(workspace, changes):
            staged, some_lent = _stage(store, workspace, changes)
            lent = lent or some_lent
            if store.state(_PENDING) is None:
                store.set_state(_PENDING, goal.encode())
            store.commit()
            store.replacing = True
            # Stopping here would leave a mix.
            workspace.take_time()
            _apply(workspace, changes, staged)
            store.expect_folders(0)
        flush(workspace.root)
        present = Reading(store, workspace, Saving.CHECK if lent else Saving.COPY).run()
        applied = {change.path for change in changes}
        remaining = compare(store, present, goal.target)
        unequal = [change.path for change in applicable(remaining)]
        # One that something keeps writing cannot be read either.
        unequal += [item.path for item in remaining if item.left_alone and item.path in applied]
        if not unequal:
            break
    given, lost = _end_sharing(store, goal, store.contents_of(present))
    unkept = [change.path for change in done if change.old and change.old.value in lost]
    now = None if lent or given or lost else store.add_point(present).id
    restored = Restored(goal.before, now, describe(done), named(unequal), named(unkept))
    store.set_state(_PENDING, None)
    ended.remember(
        store,
        Ended(
            goal.request_id,
            goal.before,
            now=now,
            changes=restored.changes,
            unequal=restored.unequal,
            unkept=restored.unkept,
            asked_at=goal.asked_at,
        ),
    )
    store.commit()
    return restored


@contextlib.contextmanager
def _writable_folders(workspace: Workspace, changes: list[Change]) -> Iterator[None]:
    """Check that every folder to change can be changed, before anything is.

    A read-only folder of the sandbox user's own is opened meanwhile. Those of others are named
    all at once, for their owners to open (:func:`open_folders`).
    """
    opened: dict[str, int] = {}
    closed: dict[int, list[str]] = {}
    try:
        for folder in sorted({split(change.path)[0] for change in changes}):
            try:
                found = open_beneath(workspace.root, folder, os.O_RDONLY | os.O_DIRECTORY)
            except OSError as exc:
                if exc.errno in MOVED:
                    continue  # The restore makes it.
                raise HistoryError(
                    "not_writable", "a folder cannot be changed", path=folder
                ) from exc
            try:
                seen = os.fstat(found)
                mine = seen.st_uid == os.geteuid()
                sticky = bool(seen.st_mode & stat.S_ISVTX) and not mine
                if os.access(f"/proc/self/fd/{found}", os.W_OK | os.X_OK) and not sticky:
                    continue
                if not mine:
                    closed.setdefault(seen.st_uid, []).append(folder)
                    continue
                opened[folder] = stat.S_IMODE(seen.st_mode)
                os.fchmod(found, opened[folder] | 0o700)
            finally:
                os.close(found)
        if closed:
            first = min(folder for folders in closed.values() for folder in folders)
            raise HistoryError(
                "not_writable", "a folder cannot be changed", path=first, closed=closed
            )
        yield
    finally:
        for folder, mode in opened.items():
            with contextlib.suppress(OSError):
                found = open_beneath(workspace.root, folder, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fchmod(found, mode)
                finally:
                    os.close(found)


def open_folders(workspace: str, folders: list[str]) -> int:
    """Let the group change those of ``folders`` that are the caller's own; how many it did.

    An agent's command can make folders that only the agent may change, as ``tar`` and ``cp -r`` do.
    Runs as the agent, and never through a link.
    """
    if os.geteuid() == 0:
        raise HistoryError("unsupported", "root opens no folder")
    root = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    done = 0
    try:
        for folder in folders:
            with contextlib.suppress(OSError):
                found = open_beneath(root, folder, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    seen = os.fstat(found)
                    if seen.st_uid == os.geteuid():
                        # With the sticky bit, only the owner of a file could replace it.
                        mode = stat.S_IMODE(seen.st_mode) & ~stat.S_ISVTX
                        os.fchmod(found, mode | stat.S_IRWXG)
                        done += 1
                finally:
                    os.close(found)
    finally:
        os.close(root)
    return done


def _stage(store: Store, workspace: Workspace, changes: list[Change]) -> tuple[list[_Staged], bool]:
    """Make every file and link the restore needs, checked, beside the workspace.

    Also says whether some are the store's own files, for lack of room.
    """
    store.clear_staging()
    _check_moving(store, workspace)
    staged: list[_Staged] = []
    modes: list[tuple[str, int]] = []
    lent: set[bytes] = set()
    store.expect_folders(sum(1 for item in changes if item.new and item.new.kind == DIRECTORY))
    store.claim(0)
    large = store.large_contents()
    # The large ones last: on a full disk only they can be lent, and the others need what room it has.
    for change in sorted(
        changes, key=lambda change: bool(change.new and change.new.value in large)
    ):
        entry = change.new
        if entry is None or entry.kind == DIRECTORY:
            continue
        file = f"{store.staging}/{len(staged)}"
        if entry.kind == FILE:
            # Lent twice, two files of the workspace would be one.
            if store.write_out(entry.value, file, may_lend=entry.value not in lent):
                lent.add(entry.value)
            modes.append((file, entry.mode))
        else:
            store.claim(0)
            os.symlink(entry.value, os.fsencode(file))
        staged.append(_Staged(change.path, file))
    with ThreadPoolExecutor(workspace.readers) as pool:
        for start in range(0, len(modes), _BATCH):
            list(pool.map(lambda item: os.chmod(*item), modes[start : start + _BATCH]))
    # Renaming a file whose contents are not on the disk yet could leave an empty one after a crash.
    folder = os.open(store.staging, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        flush(folder)
    finally:
        os.close(folder)
    return staged, bool(lent)


def _check_moving(store: Store, workspace: Workspace) -> None:
    """Check that a file can be renamed from the store into the workspace, before one has to be.

    The kernel compares the two mounts before it looks for the file, so none is needed.
    """
    try:
        os.rename(f"{store.staging}/none", "none", dst_dir_fd=workspace.root)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise HistoryError(
            "unsupported", "the history is not on the workspace's filesystem"
        ) from exc


def _apply(workspace: Workspace, changes: list[Change], staged: list[_Staged]) -> None:
    """Delete, make folders, and move the staged files into place, in that order.

    What fails because the workspace changed meanwhile is found by the check that follows.
    """

    def is_folder(change: Change, new: bool) -> bool:
        entry = change.new if new else change.old
        return entry is not None and entry.kind == DIRECTORY

    by_depth = sorted(changes, key=lambda change: change.path.count("/"))
    for change in reversed(by_depth):
        if change.old is None:
            continue
        old_folder = is_folder(change, new=False)
        if change.new is None or old_folder != is_folder(change, new=True):
            _change(workspace, change.path, os.rmdir if old_folder else os.unlink)
    for change in by_depth:
        if is_folder(change, new=True):
            _change(workspace, change.path, os.mkdir)
    for item in staged:
        _change(workspace, item.path, functools.partial(_move, item.file))


def _move(file: str, name: str, *, dir_fd: int) -> None:
    os.rename(file, name, dst_dir_fd=dir_fd)


def _change(workspace: Workspace, path: str, change: Callable[..., None]) -> None:
    """Make one change to ``path``, in its folder as it is now and never through a link."""
    folder, name = split(path)
    try:
        opened = open_beneath(workspace.root, folder, os.O_PATH | os.O_DIRECTORY)
        try:
            change(name, dir_fd=opened)
        finally:
            os.close(opened)
    except OSError as exc:
        if exc.errno not in (*MOVED, errno.EEXIST, errno.EISDIR, errno.ENOTEMPTY):
            raise

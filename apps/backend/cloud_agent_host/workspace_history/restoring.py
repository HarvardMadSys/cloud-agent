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
from typing import TYPE_CHECKING, NamedTuple

from cloud_agent_host.workspace_history.guest_files import (
    MOVED,
    HistoryError,
    flush,
    open_beneath,
    split,
)
from cloud_agent_host.workspace_history.store import DIRECTORY, FILE
from cloud_agent_host.workspace_history.tree import (
    Change,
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
    changes: list[Change]
    #: Paths that could not be made equal, because something kept writing them.
    unequal: list[str]


class _Staged(NamedTuple):
    path: str
    file: str


def restore(store: Store, workspace: Workspace, point_id: str) -> Restored:
    """Save the present state as a point, then make the workspace equal to ``point_id``."""
    return _restore_tree(store, workspace, store.point(point_id).root)


def finish_pending(store: Store, workspace: Workspace) -> Restored | None:
    """Finish the restore a killed program left half done, if there is one.

    What it found then is saved as well: something may have written to the workspace since.
    """
    pending = store.state(_PENDING)
    if pending is None:
        return None
    target, before = pending[:32], pending[32:].decode()
    # With time of its own: what the command may take is not meant for this.
    unhurried = Workspace(workspace.path, threads=workspace.threads, limits=Limits())
    try:
        return _restore_tree(store, unhurried, target)._replace(before=before)
    except HistoryError as exc:
        # Trying again would fail every later command the same way.
        store.set_state(_PENDING, None)
        store.commit()
        raise HistoryError(
            "unfinished_restore",
            f"an interrupted restore could not be finished: {exc}",
            path=exc.path,
            before=before,
        ) from exc
    finally:
        unhurried.close()


def _restore_tree(store: Store, workspace: Workspace, target: bytes) -> Restored:
    store.free_reserve()
    present = Reading(store, workspace, Saving.LINK).run()
    before = store.add_point(present)
    changes = compare(store, present, target)
    try:
        now, unequal = _reach(store, workspace, present, target, before.id)
    except (HistoryError, OSError):
        if store.state(_PENDING) is None:
            # Nothing was replaced, and the point may share files with the workspace.
            store.forget([before.id])
            store.collect()
        raise
    return Restored(before.id, now, changes, unequal)


def _reach(
    store: Store, workspace: Workspace, present: bytes, target: bytes, before: str
) -> tuple[str | None, list[str]]:
    """Apply what differs until nothing does. The point made of the result, and what still differs."""
    lent = False
    unequal: list[str] = []
    for _ in range(_ROUNDS):
        changes = _to_apply(compare(store, present, target))
        if not changes:
            break
        with _writable_folders(workspace, changes):
            staged, some_lent = _stage(store, workspace, changes)
            lent = lent or some_lent
            if store.state(_PENDING) is None:
                store.set_state(_PENDING, target + before.encode())
            store.commit()
            _apply(workspace, changes, staged)
        flush(workspace.root)
        present = Reading(store, workspace, Saving.CHECK if lent else Saving.COPY).run()
        unequal = [change.path for change in _to_apply(compare(store, present, target))]
        if not unequal:
            break
    kept = store.unshare()
    store.set_state(_PENDING, None)
    now = store.add_point(present).id if kept and not lent else None
    store.commit()
    return now, unequal


def _to_apply(changes: list[Change]) -> list[Change]:
    """Without what is left alone, and without folders that have to stay because they hold it."""
    kept = set()
    for change in changes:
        if change.left_alone and change.old is not None:
            folder = split(change.path)[0]
            while folder:
                kept.add(folder)
                folder = split(folder)[0]
    return [
        change
        for change in changes
        if not change.left_alone
        and not (change.path in kept and change.old and change.old.kind == DIRECTORY)
    ]


@contextlib.contextmanager
def _writable_folders(workspace: Workspace, changes: list[Change]) -> Iterator[None]:
    """Check that every folder to change can be changed, before anything is.

    A read-only folder of the sandbox user's own is opened meanwhile. One of an agent's cannot be.
    """
    opened: dict[str, int] = {}
    try:
        for folder in {split(change.path)[0] for change in changes}:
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
                    raise HistoryError("not_writable", "a folder cannot be changed", path=folder)
                opened[folder] = stat.S_IMODE(seen.st_mode)
                os.fchmod(found, opened[folder] | 0o700)
            finally:
                os.close(found)
        yield
    finally:
        for folder, mode in opened.items():
            with contextlib.suppress(OSError):
                found = open_beneath(workspace.root, folder, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fchmod(found, mode)
                finally:
                    os.close(found)


def _stage(store: Store, workspace: Workspace, changes: list[Change]) -> tuple[list[_Staged], bool]:
    """Make every file and link the restore needs, checked, beside the workspace.

    Also says whether some are the store's own files, for lack of room.
    """
    store.clear_staging()
    lent = False
    staged: list[_Staged] = []
    modes: list[tuple[str, int]] = []
    for change in changes:
        entry = change.new
        if entry is None or entry.kind == DIRECTORY:
            continue
        file = f"{store.staging}/{len(staged)}"
        if entry.kind == FILE:
            lent = store.write_out(entry.value, file) or lent
            modes.append((file, entry.mode))
        else:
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
    return staged, lent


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

"""The command line: one JSON request as the argument, one JSON answer on stdout.

A failure exits 1 and answers ``{"error": code, "message": ...}``; the codes are those of
:class:`.guest_files.HistoryError`.
"""

from __future__ import annotations

import bisect
import collections
import contextlib
import errno
import gc
import itertools
import json
import os
import signal
import sys
import traceback
from typing import TYPE_CHECKING, Any

from cloud_agent_host.workspace_history.guest_files import UMASK, HistoryError, printable
from cloud_agent_host.workspace_history.restoring import (
    Interrupted,
    Restored,
    applicable,
    earlier_restore,
    finish_pending,
    open_folders,
    restore,
)
from cloud_agent_host.workspace_history.store import DIRECTORY, Store, discard
from cloud_agent_host.workspace_history.tree import (
    Limits,
    Reading,
    Saving,
    Workspace,
    compare,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.workspace_history.tree import Change

#: Paths an answer names, and their length together; the counts cover all of them.
_NAMED = 200
_NAMED_CHARACTERS = 50_000
#: The room in an answer for the folders that others have to open. A restore that needs more of
#: them names the rest when it is tried again.
_CLOSED_CHARACTERS = 500_000


def describe(changes: list[Change]) -> dict[str, Any]:
    """What going from the old to the new tree does, for its owner. Folders are not counted."""
    counts: collections.Counter[str] = collections.Counter()
    named: dict[str, list[str]] = {"returns": [], "changes": [], "goes": [], "left_alone": []}
    characters = 0
    doing = {change.path for change in applicable(changes)}
    for change in sorted(changes, key=lambda change: change.path):
        if change.left_alone:
            what = "left_alone"
        elif change.new is None or change.new.kind == DIRECTORY:
            if change.old is None or change.old.kind == DIRECTORY:
                continue
            what = "goes"
        elif change.path not in doing:
            # A folder in its place holds something that stays.
            what = "left_alone"
        elif change.old is None or change.old.kind == DIRECTORY:
            what = "returns"
        else:
            what = "changes"
        counts[what] += 1
        if len(named[what]) < _NAMED and characters < _NAMED_CHARACTERS:
            named[what].append(printable(change.path))
            characters += len(change.path)
    return {what: {"count": counts[what], "paths": paths} for what, paths in named.items()}


def _capture(store: Store, workspace: Workspace, request: dict[str, Any]) -> dict[str, Any]:
    most_bytes = request.get("most_bytes", 512 * 1024 * 1024)
    reading = Reading(store, workspace, Saving.COPY, most_bytes=most_bytes)
    root = reading.run()
    points = store.points()
    # An unchanged workspace needs no second point: the last one is the same state.
    point = points[-1] if points and points[-1].root == root else store.add_point(root)
    if not store.trim(
        most_points=request.get("most_points", 20), most_bytes=most_bytes, keep=request.get("keep")
    ):
        store.rollback()
        raise HistoryError("too_large", "the workspace is larger than its history may be")
    store.commit()
    _set_room_aside(store)
    return {"point": point.id, "files": reading.files, "read": reading.read, "bytes": store.size()}


def _compare(store: Store, workspace: Workspace, request: dict[str, Any]) -> dict[str, Any]:
    target = store.point(request["point"]).root
    present = Reading(store, workspace, Saving.LOOK).run()
    return describe(compare(store, present, target))


def _restore(store: Store, workspace: Workspace, request: dict[str, Any]) -> dict[str, Any]:
    done = restore(store, workspace, request["point"], request.get("id", ""))
    _set_room_aside(store)
    return _done(done)


def _set_room_aside(store: Store) -> None:
    """For the next restore. What was asked for is done, with this or without."""
    with contextlib.suppress(OSError):
        store.fill_reserve()


def _forget(store: Store, _workspace: Workspace, request: dict[str, Any]) -> dict[str, Any]:
    store.forget(request["points"])
    store.collect()
    return {"bytes": store.size()}


_COMMANDS: dict[str, Callable[[Store, Workspace, dict[str, Any]], dict[str, Any]]] = {
    "capture": _capture,
    "compare": _compare,
    "restore": _restore,
    "forget": _forget,
}


def run(request: dict[str, Any]) -> dict[str, Any]:
    """Answer one request. A capture that finds the history damaged starts a new one.

    Not one that has a point to ``keep``, which the damage may have spared.
    """
    if request["command"] == "open":
        # Run by the folders' owner, who may not read the store.
        return {"opened": open_folders(request["workspace"], json.load(sys.stdin))}
    try:
        return {**_run_once(request), "restarted": False}
    except HistoryError as exc:
        if exc.code != "damaged" or request["command"] != "capture" or request.get("keep"):
            raise
    discard(request["store"])
    return {**_run_once(request), "restarted": True}


def _run_once(request: dict[str, Any]) -> dict[str, Any]:
    store = Store(request["store"], spend_reserve=request["command"] == "restore")
    try:
        limits = Limits(**request.get("limits", {}))
        workspace = Workspace(
            request["workspace"],
            threads=request.get("threads", 1),
            limits=limits,
            copied_at=request.get("copied_at"),
        )
        try:
            # A restore that was cut short comes first: until then the workspace is a mix.
            store.require_time = workspace.require_time
            finished = finish_pending(store, workspace, request.get("id", ""))
            earlier = _earlier(store, request, finished)
            answer = _COMMANDS[request["command"]](store, workspace, request)
        finally:
            workspace.close()
    finally:
        store.close()
    return {
        **answer,
        "earlier_restore": earlier,
        "finished_restore": _done(finished) if isinstance(finished, Restored) else None,
        "interrupted_restore": finished.before if isinstance(finished, Interrupted) else None,
    }


def _earlier(
    store: Store, request: dict[str, Any], finished: Restored | Interrupted | None
) -> dict[str, Any] | None:
    """The last restore before this command, which the host may know nothing of, and its ``id``."""
    if request["command"] not in ("capture", "restore"):
        return None
    found = earlier_restore(store, {request.get("id", ""), request.get("known_restore", "")})
    if found is None:
        return None
    request_id, done = found
    if isinstance(done, Interrupted):
        return {"id": request_id, "error": "unfinished_restore", "before": done.before}
    # The one this command has just finished knows more than what is remembered of it.
    return {"id": request_id, **_done(finished if isinstance(finished, Restored) else done)}


def _done(done: Restored) -> dict[str, Any]:
    return {
        "before": done.before,
        "now": done.now,
        "repeated": done.repeated,
        "unequal": [printable(path) for path in done.unequal[:_NAMED]],
        "unkept": [printable(path) for path in done.unkept[:_NAMED]],
        **describe(done.changes),
    }


def _closed(folders: dict[int, list[str]]) -> dict[int, list[str]]:
    """``folders`` as far as an answer has room for them, and at least one of each owner's."""
    named: dict[int, list[str]] = {}
    room = _CLOSED_CHARACTERS // max(len(folders), 1)
    for owner, theirs in folders.items():
        ends = itertools.accumulate(len(json.dumps(folder)) + 2 for folder in theirs)
        named[owner] = theirs[: max(1, bisect.bisect_right(list(ends), room))]
    return named


def main(arguments: list[str]) -> int:
    """Run the one request in ``arguments``."""
    os.umask(UMASK)
    # One short run that frees next to nothing before it ends.
    gc.disable()
    try:
        request = json.loads(arguments[0])
        # Whoever asked waits no longer than this, and cannot end this process from outside the
        # sandbox. A kill at any moment is safe: the next command goes on from what is stored.
        signal.alarm(request.get("ends_after", 0))
        answer, status = run(request), 0
    except HistoryError as exc:
        answer, status = {"error": exc.code, "message": str(exc)}, 1
        if exc.path is not None:
            answer["path"] = printable(exc.path)
        if exc.before is not None:
            answer["before"] = exc.before
        if exc.closed:
            answer["closed"] = _closed(exc.closed)
    except OSError as exc:
        full = exc.errno in (errno.ENOSPC, errno.EDQUOT)
        answer = {"error": "no_space" if full else "failed", "message": exc.strerror or str(exc)}
        status = 1
    except Exception as exc:
        traceback.print_exc()
        answer, status = {"error": "failed", "message": type(exc).__name__}, 1
    json.dump(answer, sys.stdout)
    sys.stdout.flush()
    return status


if __name__ == "__main__":
    # Freeing what a large workspace took in memory costs time and gains nothing.
    os._exit(main(sys.argv[1:]))

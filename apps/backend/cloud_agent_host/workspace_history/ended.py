"""What became of the last restores, kept in the store until the control plane is known to have it.

The answer to a request can be lost with the host or its connection, while the program goes on, or
is finished by the next command.
"""

from __future__ import annotations

import bisect
import collections
import itertools
import json
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any

from cloud_agent_host.workspace_history.guest_files import printable, split
from cloud_agent_host.workspace_history.store import DIRECTORY

if TYPE_CHECKING:
    from cloud_agent_host.workspace_history.store import Store
    from cloud_agent_host.workspace_history.tree import Change

#: Paths an answer names, and their length together; the counts cover all of them.
_NAMED = 200
_NAMED_CHARACTERS = 50_000
#: The restores a store remembers, and how much of the names of each. A restore on a full disk has to
#: find room for them (``store._ROOM_TO_END``).
_KEPT = 8
_KEPT_NAMES = 20
_KEPT_CHARACTERS = 4_000
_STATE = "ended"
_HEARD = "heard"


@dataclass(frozen=True)
class Heard:
    """The time that the list of ended restores covers, by the control plane's clock.

    A restore asked for up to ``until`` that is not on the list is refused from now on. If it was
    asked for after ``since``, it was not done either; of an earlier one this store does not know,
    being newer, or having forgotten it. Both are in microseconds, and 0 before the first run.
    """

    since: int = 0
    until: int = 0


@dataclass(frozen=True)
class Ended:
    """A restore that ended, or that was given up half way (``halted``)."""

    id: str
    #: The point that puts back what it replaced.
    before: str
    halted: bool = False
    now: str | None = None
    changes: dict[str, Any] = field(default_factory=dict)
    unequal: list[str] = field(default_factory=list)
    unkept: list[str] = field(default_factory=list)
    #: The control plane knows of it. The last one is kept still, for a repeat of its request.
    confirmed: bool = False


def _load(store: Store) -> list[Ended]:
    data = store.state(_STATE)
    return [] if data is None else [Ended(**item) for item in json.loads(data)]


def _save(store: Store, restores: list[Ended]) -> None:
    kept = [item for item in restores[:-1] if not item.confirmed] + restores[-1:]
    if len(kept) > _KEPT:
        # Those forgotten here were asked for before the last one, which :func:`hear` was told of.
        until = heard(store).until
        _set_heard(store, Heard(until, until))
    data = json.dumps([asdict(item) for item in kept[-_KEPT:]])
    store.set_state(_STATE, data.encode())


def remember(store: Store, restore: Ended) -> None:
    """Add a restore, for a repeat of its request and for :func:`unconfirmed`."""
    if not restore.id:
        return
    changes = {
        what: {"count": part["count"], "paths": _some(part["paths"])}
        for what, part in restore.changes.items()
    }
    brief = replace(
        restore, changes=changes, unequal=_some(restore.unequal), unkept=_some(restore.unkept)
    )
    _save(store, [item for item in _load(store) if item.id != restore.id] + [brief])


def _some(paths: list[str]) -> list[str]:
    ends = list(itertools.accumulate(map(len, paths[:_KEPT_NAMES])))
    return paths[: max(1, bisect.bisect_right(ends, _KEPT_CHARACTERS))]


def heard(store: Store) -> Heard:
    """What the list of ended restores covers."""
    data = store.state(_HEARD)
    return Heard() if data is None else Heard(**json.loads(data))


def _set_heard(store: Store, known: Heard) -> None:
    store.set_state(_HEARD, json.dumps(asdict(known)).encode())


def hear(store: Store, until: int) -> None:
    """Refuse every restore asked for up to ``until`` from now on, unless it was done."""
    known = heard(store)
    if until > known.until:
        _set_heard(store, Heard(known.since or until, until))


def find(store: Store, request_id: str) -> Ended | None:
    """The restore that ``request_id`` asked for, if it is remembered."""
    return next((item for item in _load(store) if request_id and item.id == request_id), None)


def is_kept(store: Store, point: str) -> bool:
    """Whether ``point`` can still be gone back to."""
    return any(kept.id == point for kept in store.points())


def confirm(store: Store, requests: list[str]) -> None:
    """Note that the control plane knows the end of ``requests``."""
    restores = _load(store)
    if any(item.id in requests and not item.confirmed for item in restores):
        _save(
            store,
            [replace(item, confirmed=item.confirmed or item.id in requests) for item in restores],
        )


def unconfirmed(store: Store, *, but: str) -> list[dict[str, Any]]:
    """What became of the restores whose requests may never have been answered, oldest first.

    ``before`` is none once that point was dropped.
    """
    return [
        {
            "id": item.id,
            "before": item.before if is_kept(store, item.before) else None,
            **({"error": "unfinished_restore"} if item.halted else {}),
            **item.changes,
            "unequal": item.unequal,
        }
        for item in _load(store)
        if not item.confirmed and item.id != but
    ]


def applicable(changes: list[Change]) -> list[Change]:
    """What a restore does of ``changes``.

    Not what is left alone, and not what would replace a folder that holds something left alone.
    """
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


def named(paths: list[str]) -> list[str]:
    """The first of ``paths``, as an answer names them."""
    return [printable(path) for path in paths[:_NAMED]]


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

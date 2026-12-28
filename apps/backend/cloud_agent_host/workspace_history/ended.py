"""What became of the last restores, kept in the store for a control plane that never learnt it.

The answer to a request can be lost with the host or its connection, while the program goes on, or
is finished by the next command.
"""

from __future__ import annotations

import bisect
import collections
import hashlib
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
#: Beside the list and not in it, so that an earlier release of this program can still read that.
_HEARD = "heard"
_ASKED = "asked"


@dataclass(frozen=True)
class Heard:
    """The time that the list of ended restores covers, in microseconds of the control plane's clock.

    A restore asked for up to ``until`` that is not on the list is refused from now on. If it was
    asked for after ``since`` too, it was not done either. Of an earlier one the list cannot tell:
    the restore was forgotten, or done in another container, whose files and history this one took
    over from a checkpoint made before it, or done by an earlier release, which drops restores from
    the list without a word here. ``since`` is 0 while no time is known from which the list is whole.
    """

    container_id: str = ""
    since: int = 0
    until: int = 0
    #: Whether ``since`` begins with the second time to come and not the first: the run that brings
    #: the first may have been reserved before a restore of the time that the list cannot tell of.
    again: bool = False
    #: The list as this release left it (:func:`_digest`).
    ended: str = ""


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
    #: What an earlier release noted of a restore that it need not tell of. It means nothing here.
    confirmed: bool = False


def _load(store: Store) -> list[Ended]:
    data = store.state(_STATE)
    return [] if data is None else [Ended(**item) for item in json.loads(data)]


def _digest(store: Store) -> str:
    data = store.state(_STATE)
    return "" if data is None else hashlib.sha256(data).hexdigest()


def _asked(store: Store) -> dict[str, int]:
    """When restores were asked for, by request."""
    data = store.state(_ASKED)
    return {} if data is None else json.loads(data)


def ask(store: Store, request_id: str, asked_at: int) -> None:
    """Note when a restore was asked for, with whatever commit comes first of its own."""
    store.set_state(_ASKED, json.dumps({**_asked(store), request_id: asked_at}).encode())


def _save(store: Store, restores: list[Ended]) -> None:
    known, asked = heard(store), _asked(store)
    if known.since:
        # Those asked for up to one that is forgotten here can no longer be told from it.
        forgotten = [asked.get(item.id, known.until) for item in restores[:-_KEPT]]
        known = replace(known, since=max(known.since, *forgotten, 0))
    kept = restores[-_KEPT:]
    store.set_state(_STATE, json.dumps([asdict(item) for item in kept]).encode())
    times = {item.id: asked[item.id] for item in kept if item.id in asked}
    store.set_state(_ASKED, json.dumps(times).encode())
    _set_heard(store, known)


def remember(store: Store, restore: Ended) -> None:
    """Add a restore, for a repeat of its request and for :func:`told`."""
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
    known = Heard() if data is None else Heard(**json.loads(data))
    return known if known.ended == _digest(store) else replace(known, since=0, again=True)


def _set_heard(store: Store, known: Heard) -> None:
    known = replace(known, ended=_digest(store))
    store.set_state(_HEARD, json.dumps(asdict(known)).encode())


def hear(store: Store, until: int, container_id: str) -> None:
    """Refuse every restore asked for up to ``until`` from now on, unless it was done."""
    known = heard(store)
    if known.container_id != container_id:
        # A new chat has no container before this one.
        known = Heard(container_id, until=known.until, again=bool(known.container_id))
    if until > known.until:
        since = known.since or (0 if known.again else until)
        known = replace(known, since=since, until=until, again=False)
    _set_heard(store, known)


def covered(store: Store) -> dict[str, int]:
    """The time that :func:`told` covers, as the control plane is told it."""
    known = heard(store)
    return {"since": known.since or known.until, "until": known.until}


def find(store: Store, request_id: str) -> Ended | None:
    """The restore that ``request_id`` asked for, if it is remembered."""
    return next((item for item in _load(store) if request_id and item.id == request_id), None)


def is_kept(store: Store, point: str) -> bool:
    """Whether ``point`` can still be gone back to."""
    return any(kept.id == point for kept in store.points())


def told(store: Store, *, but: str) -> list[dict[str, Any]]:
    """What became of the last restores, oldest first, for whoever never had an answer.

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
        if item.id != but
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

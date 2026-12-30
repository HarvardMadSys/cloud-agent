"""The one save of the configuration: every document of it in the caller's transaction, or none.

What a document is stored in says :mod:`cloud_agent.storage._sql.documents`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, ClassVar

from cloud_agent.domain.audited_changes import (
    RecordedChange,
    audited_changes,
    recorded_changes,
    recorded_value,
)
from cloud_agent.domain.compute_forms import as_text
from cloud_agent.domain.configuration import (
    ConfigurationChanged,
    RelatedChange,
    SavedDocument,
    SettingConflict,
    SettingRefusal,
    SettingsRefused,
)
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.compute_admission import lock_compute_topology
from cloud_agent.storage._sql.runner_policy import lock_runner_policy

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from datetime import datetime

    from cloud_agent.domain.configuration import DocumentName, Edit, RefusalReason

#: How many revisions a review may be behind and still be compared setting by setting. The records
#: are read with the document locked.
_MAX_REVISIONS_READ = 1000

_POLICY_ROW_SQL = "SELECT 1 FROM agent_runner_policy WHERE id FOR UPDATE"
_RECORDS_SQL = """
SELECT action, details::text AS details, COALESCE(actor_label, actor_id) AS by, created_at AS at
FROM agent_admin_audit_log
WHERE target_type = $1 AND target_id = $2 AND action = ANY($3::text[])
ORDER BY id DESC LIMIT $4
"""


@dataclass(frozen=True)
class Record:
    """What the audit trail says of one revision of a document."""

    revision: int
    #: The settings it changed, by key.
    changes: Mapping[str, RecordedChange]
    by: str
    at: datetime


def read_records(rows: Sequence[Any], former_names: Mapping[tuple[str, str], str]) -> list[Record]:
    """The rows that say a revision and what it replaced; not every one of an earlier release does.

    A setting is named as this release names it, by ``former_names``.
    """
    records = []
    for row in rows:
        details = json.loads(row["details"])
        changes = recorded_changes(details)
        if {"revision", "changes"} <= details.keys() and all(one.has_previous for one in changes):
            by_key = {former_names.get((row["action"], one.key), one.key): one for one in changes}
            records.append(Record(details["revision"], by_key, row["by"], row["at"]))
    return records


class Document:
    """One document of a save: its row, locked until the transaction ends, and what is saved.

    :meth:`load` fills ``revision`` and ``before``, and :meth:`hold` ``after`` as well. The values are in the form the audit
    record compares: a setting nobody saved is absent.

    ``refused`` is what the caller refused already, each value alone. The rest is checked without
    those settings, so one mistake is not reported twice.
    """

    #: Its place in the order in which a save locks its documents; servers follow each other by
    #: name. The application settings come first, before any other lock: a scan of the MCP directory
    #: holds their row for as long as it writes, and a save that waited for it with the policy lock
    #: in hand would stop every server from taking turns.
    order: ClassVar[int]
    #: Whether the save needs the runner policy to itself.
    changes_policy: ClassVar[bool] = False
    #: Whether it changes when a server takes turns, which nothing may read meanwhile.
    changes_admission: ClassVar[bool] = False
    #: The settings whose value is never recorded or answered, each with those that say where it
    #: is sent.
    secrets: ClassVar[Mapping[str, Collection[str]]] = {}
    #: Whether a setting that was changed and is again what it was counts as unchanged.
    forgives_changes_put_back: ClassVar[bool] = True
    #: What a setting that is not saved reads as in a record; without it, ``None``.
    unset: ClassVar[Mapping[str, Any]] = {}
    #: What its records are filed under, and the actions they have.
    target_type: ClassVar[str] = "setting"
    actions: ClassVar[tuple[str, ...]]
    #: The one setting that an action changes, for those that change no other.
    alone: ClassVar[Mapping[str, str]] = {}
    #: The key of a setting that an earlier release recorded under another name, by the action and
    #: that name.
    former_names: ClassVar[Mapping[tuple[str, str], str]] = {}
    #: Whether such a record has the value as this release stores it, so that a review can be
    #: compared with it.
    former_values_fit: ClassVar[bool] = False
    #: Which records ``l`` are of the document that ``{target}`` names, where there are several.
    of_target_sql: ClassVar[str] = ""

    def __init__(self, edit: Edit, refused: Sequence[SettingRefusal] = ()) -> None:
        self.refused = tuple(refused)
        keys = {refusal.key for refusal in refused}
        self.edit = replace(
            edit, changes={key: value for key, value in edit.changes.items() if key not in keys}
        )
        #: Why a stored value cannot be used, by setting; :meth:`load` fills it.
        self.problems: dict[str, str] = {}
        #: The documents of the save, itself included, by name and server.
        self.beside: Mapping[tuple[DocumentName, str | None], Document] = {}
        self.actor_id = ""
        self.revision = 0
        self.before: dict[str, Any] = {}
        self.after: dict[str, Any] = {}

    # What each document says for itself.

    @property
    def target_id(self) -> str:
        """The target its records are filed under."""
        raise NotImplementedError

    @property
    def missing(self) -> bool:
        """Whether there is no such document; :meth:`refusals` says so."""
        return False

    def knows(self, key: str) -> bool:
        """Whether this release has a setting of that key."""
        raise NotImplementedError

    async def load(self, conn: Any, *, lock: bool = False) -> None:
        """Read the row, and lock it for a save."""
        raise NotImplementedError

    async def fixed(self, conn: Any) -> dict[str, str]:
        """Why a setting cannot be changed now, whatever its new value."""
        del conn
        return {}

    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        """What of ``after`` cannot be saved, checked against the other values and the database."""
        raise NotImplementedError

    async def write(self, conn: Any, *, raised: int = 1) -> int:
        """Store ``after`` and raise the revision by ``raised``; the revision then."""
        raise NotImplementedError

    def seen(self, key: str, stored: Any) -> Any:
        """What an administrator sees of a stored value, ``None`` where there is none."""
        return self.unset.get(key) if stored is None else stored

    def asks(self, key: str) -> bool:
        """Whether a change of ``key`` by somebody else keeps the save from setting it."""
        del key
        return True

    def was(self, key: str, stored: Any) -> Any:
        """What an administrator saw of a value that is stored no more, as far as that is known."""
        return self.seen(key, stored)

    def goes_with(self, key: str) -> Collection[str]:
        """The settings that the new value of ``key`` was reviewed with: where a secret is sent."""
        return self.secrets.get(key, ()) if key in self.after else ()

    @property
    def defaults(self) -> Document | None:
        """The document whose setting of the same key is the default of one here, held or read."""
        return None

    def takes_defaults(self, key: str) -> Collection[str]:
        """The settings that the save sets to their default of now because it sets ``key``."""
        del key
        return ()

    def current(self, key: str) -> Any:
        """What a setting is now, saved or not."""
        return self.seen(key, self.before.get(key))

    def now(self, key: str) -> Any:
        """The same as it is told: a list as a text, and of a secret only whether it is set."""
        value = self.current(key)
        return bool(value) if key in self.secrets else as_text(value)

    def record(self) -> tuple[str, dict[str, Any]]:
        """The action that records the save, and what its details hold beside the changes."""
        return self.actions[0], {}

    # What follows from it.

    async def hold(self, conn: Any) -> None:
        """Lock the row and read it; the values it would have after the save."""
        await self.load(conn, lock=True)
        self.after = self.merged()

    def merged(self) -> dict[str, Any]:
        """``before`` with the changes; a setting returned to its default is absent."""
        values = {**self.before, **self.edit.changes}
        return {key: value for key, value in values.items() if value is not None}

    @property
    def changes(self) -> dict[str, dict[str, Any]]:
        """The settings the save changes, as its record names them."""
        before, after = (
            {key: values.get(key, self.unset.get(key)) for key in self.edit.changes}
            for values in (self.before, self.after)
        )
        return audited_changes(before, after, secrets=self.secrets)

    @property
    def saved_again(self) -> bool:
        """Whether a save without a change is one all the same."""
        return False

    @property
    def unseen(self) -> list[str]:
        """The settings that are stored differently although their value stays.

        One is set to what is its default, or returned to a default that it repeated.
        """
        changes = self.changes
        return [
            key
            for key in self.edit.changes
            if key not in changes and self.before.get(key) != self.after.get(key)
        ]

    async def records(self, conn: Any, after: int) -> list[Record]:
        """The records of the revisions after ``after``, newest first."""
        rows = await conn.fetch(
            _RECORDS_SQL,
            self.target_type,
            self.target_id,
            list(self.actions),
            self.revision - after,
        )
        return [
            record
            for record in read_records(rows, self.former_names if self.former_values_fit else {})
            if after < record.revision <= self.revision
        ]

    @classmethod
    def recorded(cls, action: str, details: Mapping[str, Any]) -> list[RecordedChange]:
        """The settings a record of ``action`` says were changed, by the keys of this release.

        Each once, also when the record has it under its former name as well.
        """
        changes = {}
        for one in recorded_changes(details):
            key = cls.former_names.get((action, one.key), one.key)
            if key in cls.secrets:
                one = replace(one, previous=bool(one.previous), value=bool(one.value), secret=True)
            previous, value = as_text(one.previous), as_text(one.value)
            changes[key] = replace(one, key=key, previous=previous, value=value)
        return list(changes.values())

    @classmethod
    def recorded_host(cls, target_id: str, details: Mapping[str, Any]) -> str | None:
        """The server a record is about; ``None`` where the document is of the deployment."""
        return None

    def refusal(self, key: str, message: str, reason: RefusalReason = "invalid") -> SettingRefusal:
        """A setting of this document that cannot be saved."""
        return SettingRefusal(self.edit.document, self.edit.target, key, message, reason)


async def compare(conn: Any, document: Document) -> None:
    """Refuse what somebody else changed as a save does, and save nothing.

    Raises:
        ConfigurationChanged: As :func:`save_documents` raises it.
    """
    await document.hold(conn)
    if conflicts := await _conflicts(conn, document):
        raise ConfigurationChanged(conflicts)


async def save_documents(
    conn: Any,
    documents: Sequence[Document],
    *,
    actor_id: str,
    admin_ip: str,
    note: str | None = None,
) -> list[SavedDocument]:
    """Save every document or none; each as it is now, in the order given.

    A document in which no value changes keeps its revision and is not recorded, also when one is
    stored that is the default, or no longer stored: only what a later release makes of it differs.

    Raises:
        ConfigurationChanged: Somebody else changed a setting of the save since it was reviewed.
        SettingsRefused: A setting needs a change.
    """
    beside = {one.edit.place: one for one in documents}
    for document in documents:
        document.beside, document.actor_id = beside, actor_id
    ordered = sorted(documents, key=lambda document: (document.order, document.edit.target or ""))
    fenced = False
    for document in ordered:
        if document.order > 0 and not fenced:
            changes_policy = any(one.changes_policy for one in ordered)
            await lock_runner_policy(conn, exclusive=changes_policy)
            if changes_policy:
                # Before the fence: a look at the pool holds the row while it waits for the fence.
                await conn.execute(_POLICY_ROW_SQL)
            await lock_compute_topology(
                conn, exclusive=any(one.changes_admission for one in ordered)
            )
            fenced = True
        await document.hold(conn)
    conflicts = [conflict for one in ordered for conflict in await _conflicts(conn, one)]
    if conflicts:
        raise ConfigurationChanged(conflicts)
    refusals = [refusal for one in ordered for refusal in await _refusals(conn, one)]
    if refusals:
        raise SettingsRefused(refusals)
    changed: dict[Document, list[RecordedChange]] = {}
    for document in ordered:
        changes = document.changes
        if not changes and not document.saved_again:
            if document.unseen:
                # What everybody sees stays, so there is nothing to conflict with or to record.
                await document.write(conn, raised=0)
            else:
                document.after = document.before
            continue
        changed[document] = [
            _answered(key, one, saved=key in document.before) for key, one in changes.items()
        ]
        document.revision = await document.write(conn)
        action, details = document.record()
        await insert_audit_row(
            conn,
            action=action,
            actor_id=actor_id,
            admin_ip=admin_ip,
            details={**details, "revision": document.revision, "changes": changes},
            reason=note,
        )
    return [
        SavedDocument(
            one.edit.document, one.edit.target, one.revision, one.after, changed.get(one, ())
        )
        for one in documents
    ]


def _answered(key: str, change: Mapping[str, Any], *, saved: bool) -> RecordedChange:
    """What the save says of a setting it changed.

    One that was not saved has no value to go back to; the record says which default was in use.
    """
    secret = "secret" in change
    previous = as_text(change["previous"]) if saved or secret else None
    return RecordedChange(key, True, previous, as_text(change["value"]), secret=secret)


@dataclass(frozen=True)
class _Changed:
    """What the records say of one setting since a revision."""

    #: Its value before the first of these changes, as recorded.
    previous: Any
    #: Who made the last of them, and when.
    by: str
    at: datetime


class _Trail:
    """The records of a document, newest first, back to the first revision that has none."""

    def __init__(self, revision: int) -> None:
        #: Of every revision after this one a record says what it changed.
        self.known_after = revision
        #: The records that name a setting, newest first, each with its previous value.
        self._changes: dict[str, list[tuple[Record, Any]]] = {}

    @classmethod
    async def read(cls, conn: Any, document: Document, after: int) -> _Trail:
        """The records after ``after``.

        A change stands when its record could not be written (``insert_audit_row``), so a revision
        may be missing. A record that names a setting this release does not have is no better than
        none: it may have another name now.
        """
        trail = cls(document.revision)
        if document.revision == after:
            return trail
        for record in await document.records(
            conn, max(after, document.revision - _MAX_REVISIONS_READ)
        ):
            if record.revision < trail.known_after:
                break
            if not all(document.knows(key) for key in record.changes):
                trail.known_after = record.revision
                break
            trail.known_after = record.revision - 1
            for key, change in record.changes.items():
                trail._changes.setdefault(key, []).append((record, change.previous))
        return trail

    def changed(self, key: str, after: int) -> _Changed | None:
        """What was done to a setting after the revision ``after``."""
        later = [one for one in self._changes.get(key, ()) if one[0].revision > after]
        if not later:
            return None
        (newest, _), (_, previous) = later[0], later[-1]
        return _Changed(previous, newest.by, newest.at)


async def _refusals(conn: Any, document: Document) -> list[SettingRefusal]:
    """What the caller refused, and what the document does of the other settings."""
    alone = {refusal.key for refusal in document.refused}
    found = [refusal for refusal in await document.refusals(conn) if refusal.key not in alone]
    return [*document.refused, *found]


async def _conflicts(conn: Any, document: Document) -> list[SettingConflict]:
    """The settings of the save that somebody else changed since they were reviewed.

    A setting that already is what the save makes it is none, nor in most documents one that is again
    what it was then. It is one as well when somebody changed what it was reviewed with: a secret was
    entered for the place that it was sent to. Without the record of every revision in between nobody
    can tell whether a setting changed, so it counts.
    """
    edit = document.edit
    if document.missing or edit.reviewed_revision is None:
        return []
    reviewed = {key: edit.reviewed_at(key) for key in edit.changes if document.asks(key)}
    # The database was put back to an earlier state: these are not the values that were reviewed.
    ahead = max(reviewed.values(), default=0) > document.revision
    changes = document.changes
    # Not what a preparation filled in: that was no setting of the pool before.
    compared = [key for key in reviewed if ahead or key in changes]
    oldest = min((reviewed[key] for key in compared), default=document.revision)
    trail = await _Trail.read(conn, document, document.revision if ahead else oldest)
    found: dict[str, SettingConflict] = {}
    for key in compared:
        told = not ahead and reviewed[key] >= trail.known_after
        change = _changed(document, key, trail, reviewed[key]) if told else None
        related = _related(document, key, trail, reviewed[key]) if told else []
        if not told or change or related:
            found[key] = _conflict(document, key, change, related)
    for key, (revision, defaults) in (await _changed_defaults(conn, document)).items():
        conflict = found.get(key) or _conflict(document, key)
        found[key] = replace(
            conflict,
            also_changed=[*conflict.also_changed, *defaults],
            defaults_revision=revision,
        )
    return [found[key] for key in edit.changes if key in found]


def _conflict(
    document: Document,
    key: str,
    change: _Changed | None = None,
    related: Sequence[RelatedChange] = (),
) -> SettingConflict:
    edit, sent_to = document.edit, document.secrets.get(key, ())
    return SettingConflict(
        edit.document,
        edit.target,
        key,
        document.now(key),
        document.revision,
        None if change is None else change.by,
        None if change is None else change.at,
        destinations=[one for one in related if one.key in sent_to],
        also_changed=[one for one in related if one.key not in sent_to],
    )


def _changed(document: Document, key: str, trail: _Trail, after: int) -> _Changed | None:
    """Who changed ``key``, unless it is as it was and the document takes that for unchanged."""
    change = trail.changed(key, after)
    if change is None or key in document.secrets or not document.forgives_changes_put_back:
        return change
    was = document.seen(key, change.previous)
    return None if was == recorded_value(document.current(key)) else change


def _related(document: Document, key: str, trail: _Trail, after: int) -> list[RelatedChange]:
    """What somebody changed of what ``key`` was reviewed with, apart from what the save sets."""
    return _changes_of(document, document.goes_with(key), trail, after)


def _changes_of(
    document: Document, keys: Collection[str], trail: _Trail, after: int
) -> list[RelatedChange]:
    """What somebody changed of ``keys``, apart from what the save sets and what is as it was."""
    name, found = document.edit.document, []
    for key in keys:
        change = None if key in document.edit.changes else _changed(document, key, trail, after)
        if change is None:
            continue
        secret = key in document.secrets
        was = bool(change.previous) if secret else document.was(key, change.previous)
        if secret or was != recorded_value(document.current(key)):
            now = document.now(key)
            found.append(RelatedChange(name, key, now, change.by, change.at, as_text(was)))
    return found


async def _changed_defaults(
    conn: Any, document: Document
) -> dict[str, tuple[int, list[RelatedChange]]]:
    """The defaults that the save would store and that somebody changed since the review.

    By the setting of the save that stores them, with the revision they have now. None is named
    where nobody can tell which were changed.
    """
    defaults, after = document.defaults, document.edit.defaults_revision
    stored = {key: keys for key in document.edit.changes if (keys := document.takes_defaults(key))}
    if defaults is None:
        return {}
    if after is None:
        # An empty default is stored only where it replaces a value. With a revision it is compared
        # anyway: it may have had one.
        stored = {
            key: keys
            for key, keys in stored.items()
            if any(
                {defaults.now(one), as_text(document.before.get(one))} - {None, ""} for one in keys
            )
        }
    if not stored:
        return {}
    if after is None or after > defaults.revision:
        return {key: (defaults.revision, []) for key in stored}
    trail = await _Trail.read(conn, defaults, after)
    if after < trail.known_after:
        return {key: (defaults.revision, []) for key in stored}
    changed = {key: _changes_of(defaults, keys, trail, after) for key, keys in stored.items()}
    return {key: (defaults.revision, changes) for key, changes in changed.items() if changes}

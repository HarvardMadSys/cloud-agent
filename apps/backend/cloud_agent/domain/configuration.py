"""One save of the configuration: the changes it holds, and the two ways it is turned down.

A document is a set of settings that are stored together and have one revision. A setting is named
by its document, its key and, for one server's own values, the server.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent.domain.errors import Refused

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from cloud_agent.domain.audited_changes import RecordedChange

DocumentName = Literal[
    "application", "servers", "server", "sandbox-archive", "compute", "autoscaling", "lease"
]
#: The documents there are several of, each with the field that names one: a server by its host, and
#: a lease by its allocation, which may have no server.
NAMED_BY: dict[DocumentName, Literal["host", "allocation_id"]] = {
    "server": "host",
    "lease": "allocation_id",
}

#: Why a value is refused, where a caller has to tell the reasons apart.
RefusalReason = Literal[
    "invalid",
    "unknown_server",
    "autoscaling_managed",
    "bucket_in_use",
    "unknown_key",
    "unverified_key",
    "key_in_use",
    "connection_unverified",
    "placement_pinned",
    "provider_in_use",
    "setup_in_use",
    "setup_unavailable",
    "setup_removed",
]


@dataclass(frozen=True)
class PreparedPool:
    """The auto-scaling policy a save would store, made before its transaction.

    It reads the server setups, whose credentials it has to open, so it is not made with the locks
    of the save in hand.
    """

    #: The revision of the policy it was made from.
    revision: int
    policy: Mapping[str, Any] = field(repr=False)
    #: The server setups the policy names, as each is now; without those that are not ready.
    setups: Mapping[str, Mapping[str, Any]] = field(repr=False)
    #: The revision of the compute defaults it was filled in from, if it was.
    compute_revision: int | None = None


@dataclass(frozen=True)
class LeaseSupport:
    """The providers that can renew a lease, and those that can replace a node."""

    renews: frozenset[str] = frozenset()
    replaces: frozenset[str] = frozenset()


class PoolMoved(Exception):
    """What the auto-scaling policy was made from was saved since. Nothing was saved."""


@dataclass(frozen=True)
class Edit:
    """The changes a save makes to one document."""

    document: DocumentName
    #: The new value of each setting; ``None`` returns it to its default, or on one server to the
    #: value for every server. A secret is among them as it was entered.
    changes: Mapping[str, Any] = field(repr=False)
    #: Which one, of a document in ``NAMED_BY``.
    target: str | None = None
    #: The revision of the values the administrator reviewed. ``None`` is a command, or the service
    #: itself, which sets a value whatever it was.
    reviewed_revision: int | None = None
    #: The same of single settings, for those that were reviewed at another revision.
    reviewed: Mapping[str, int] = field(default_factory=dict)
    #: The revision of the defaults that were reviewed, where another document has them. ``None``
    #: is not known, so a save that stores one of them is a conflict.
    defaults_revision: int | None = None
    #: For the document ``autoscaling``, what the save would store.
    pool: PreparedPool | None = None
    #: For the document ``lease``, what the deployment's providers can do.
    support: LeaseSupport = LeaseSupport()

    @property
    def place(self) -> tuple[DocumentName, str | None]:
        """What tells the document from every other one."""
        return self.document, self.target

    def reviewed_at(self, key: str) -> int:
        """The revision that a setting of the save was reviewed at."""
        return self.reviewed.get(key, self.reviewed_revision or 0)


@dataclass(frozen=True)
class SavedDocument:
    """A document after a save."""

    document: DocumentName
    target: str | None
    revision: int
    #: As they are stored. They stay in the service: a secret among them is its ciphertext.
    values: Mapping[str, Any] = field(repr=False)
    #: What the save changed, as its record has it. Empty where the document already was what the
    #: save makes it, so that the revision is of another save.
    changes: Sequence[RecordedChange] = ()


@dataclass(frozen=True)
class CurrentDocument:
    """A document as it is now."""

    document: DocumentName
    revision: int
    #: As they are stored; a setting nobody saved is absent.
    values: Mapping[str, Any] = field(repr=False)
    #: Why a setting cannot be changed now.
    fixed: Mapping[str, str] = field(default_factory=dict)
    #: Why a stored value is not used.
    problems: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ServerReport:
    """What a server that is connected says it uses, and the values of its own."""

    host: str
    own: Mapping[str, int]
    #: ``None`` from a server that has not said.
    applied: Mapping[str, int | float] | None
    archive_revision: int | None


@dataclass(frozen=True)
class RecordedSave:
    """The audit record of one save of one document."""

    id: int
    document: DocumentName
    #: The server, of its own document and of a lease whose record names one.
    host: str | None
    #: Of a lease.
    allocation_id: str | None
    #: ``None`` in the record of an earlier release.
    revision: int | None
    #: The columns of the audit row that say who saved it.
    actor: Mapping[str, Any]
    at: datetime
    note: str | None
    changes: Sequence[RecordedChange]


@dataclass(frozen=True)
class SettingRefusal:
    """A setting whose value cannot be saved. It may be the other half of a pair that was changed."""

    document: DocumentName
    target: str | None
    key: str
    message: str
    reason: RefusalReason = "invalid"


@dataclass(frozen=True)
class RelatedChange:
    """A setting that somebody else changed, and that a setting of the save was reviewed with."""

    #: Another one than the conflict's where it is the default of the setting of that key.
    document: DocumentName
    key: str
    #: What it is now; of a secret only whether it is set.
    value: Any
    by: str
    at: datetime
    #: What it was when it was reviewed, as the record of the change has it.
    previous: Any = None


@dataclass(frozen=True)
class SettingConflict:
    """A reviewed setting that somebody else changed since, or what it was reviewed with."""

    document: DocumentName
    target: str | None
    key: str
    #: What it is now; of a secret only whether it is set. ``None`` is a server without a value of
    #: its own.
    value: Any
    #: The revision of the document that has this value.
    revision: int
    #: Who changed it last, and when. ``None`` where no record says so, and where only what it was
    #: reviewed with was changed.
    by: str | None = None
    at: datetime | None = None
    #: Of a secret, the settings that say where it is sent and that were changed.
    destinations: Sequence[RelatedChange] = ()
    #: Of another setting, those that it goes with and that were changed, and the defaults that the
    #: save would store with it.
    also_changed: Sequence[RelatedChange] = ()
    #: Where such a default was changed, or nobody can tell: the revision of the defaults now.
    defaults_revision: int | None = None


class SettingsRefused(Refused):
    """A save with settings that need a change. Nothing was saved."""

    def __init__(self, refusals: Sequence[SettingRefusal]) -> None:
        self.refusals = tuple(refusals)
        count = len(self.refusals)
        super().__init__(
            "invalid",
            "settings_refused",
            "One setting needs a change." if count == 1 else f"{count} settings need a change.",
            details={"settings": [_answered(one, leaves_out="reason") for one in self.refusals]},
        )


class ConfigurationChanged(Refused):
    """A save of settings that somebody else changed since they were reviewed. Nothing was saved."""

    def __init__(self, conflicts: Sequence[SettingConflict]) -> None:
        self.conflicts = tuple(conflicts)
        super().__init__(
            "conflict",
            "configuration_changed",
            "Someone changed a setting you reviewed.",
            details={"settings": [{"value": None, **_answered(one)} for one in self.conflicts]},
        )


def names(document: DocumentName, target: str | None) -> dict[str, Any]:
    """What tells a document from every other one, as requests and answers name it."""
    return {NAMED_BY[document]: target} if document in NAMED_BY else {}


#: Which name goes with which document, for a request that has it otherwise.
WHAT_NAMES_ONE = "Name the document server by host, lease by allocation_id, and no other."


def names_one(document: DocumentName | None, **given: str | None) -> bool:
    """Whether exactly the name is ``given`` that tells ``document`` from the others of its kind."""
    named_by = {name for name, value in given.items() if value is not None}
    return named_by == ({NAMED_BY[document]} if document in NAMED_BY else set())


def _answered(one: SettingRefusal | SettingConflict, *, leaves_out: str = "") -> dict[str, Any]:
    """The fields that say something, as the answer names them (``schemas.configuration``)."""
    named = names(one.document, one.target)
    return {
        name: value
        for name, value in {**asdict(one), **named}.items()
        if name not in ("target", leaves_out) and value not in (None, (), [])
    }

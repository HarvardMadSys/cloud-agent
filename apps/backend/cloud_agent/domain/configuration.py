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
    "application", "servers", "server", "sandbox-archive", "compute", "autoscaling"
]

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
    """The auto-scaling policy a save would store, checked before its transaction.

    The check reads accounts and server setups, whose credentials it may have to open, so it does
    not run with the locks of the save in hand.
    """

    #: The revision of the policy it was made from.
    revision: int
    policy: Mapping[str, Any] = field(repr=False)
    #: The server setups the policy names, as each is now.
    setups: Mapping[str, Mapping[str, Any]] = field(repr=False)


class PoolMoved(Exception):
    """The auto-scaling policy was saved since it was prepared. Nothing was saved."""


@dataclass(frozen=True)
class Edit:
    """The changes a save makes to one document."""

    document: DocumentName
    #: The new value of each setting; ``None`` returns it to its default, or on one server to the
    #: value for every server. A secret is among them as it was entered.
    changes: Mapping[str, Any] = field(repr=False)
    #: The server, for the document ``server``.
    host: str | None = None
    #: The revision of the values the administrator reviewed. ``None`` is a command, or the service
    #: itself, which sets a value whatever it was.
    reviewed_revision: int | None = None
    #: The same of single settings, for those that were reviewed at another revision.
    reviewed: Mapping[str, int] = field(default_factory=dict)
    #: For the document ``autoscaling``, what the save would store.
    pool: PreparedPool | None = None

    @property
    def place(self) -> tuple[DocumentName, str | None]:
        """What tells the document from every other one."""
        return self.document, self.host


@dataclass(frozen=True)
class SavedDocument:
    """A document after a save."""

    document: DocumentName
    host: str | None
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
    host: str | None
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
    host: str | None
    key: str
    message: str
    reason: RefusalReason = "invalid"


@dataclass(frozen=True)
class ChangedDestination:
    """A setting that says where a secret is sent, and that somebody else changed."""

    key: str
    #: What it is now; of a secret only whether it is set.
    value: Any
    by: str
    at: datetime


@dataclass(frozen=True)
class SettingConflict:
    """A reviewed setting that somebody else changed since, or a secret that is sent elsewhere."""

    document: DocumentName
    host: str | None
    key: str
    #: What it is now; of a secret only whether it is set. ``None`` is a server without a value of
    #: its own.
    value: Any
    #: The revision of the document that has this value.
    revision: int
    #: Who changed it last, and when. ``None`` where no record says so, and for a secret of which
    #: only the destination was changed.
    by: str | None = None
    at: datetime | None = None
    #: Of a secret, the settings that say where it is sent and that were changed.
    destinations: Sequence[ChangedDestination] = ()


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


def _answered(one: SettingRefusal | SettingConflict, *, leaves_out: str = "") -> dict[str, Any]:
    """The fields that say something, as the answer names them (``schemas.configuration``)."""
    return {
        name: value
        for name, value in asdict(one).items()
        if name != leaves_out and value not in (None, (), [])
    }

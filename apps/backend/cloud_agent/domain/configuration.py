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

DocumentName = Literal["application", "servers", "server", "sandbox-archive"]

#: Why a value is refused, where a caller has to tell the reasons apart.
RefusalReason = Literal["invalid", "unknown_server", "autoscaling_managed", "bucket_in_use"]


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


@dataclass(frozen=True)
class CurrentDocument:
    """A deployment-wide document as it is now."""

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
class RecordedChange:
    """One setting in the record of a save."""

    key: str
    #: The record of an earlier release may hold no previous value.
    has_previous: bool
    #: Of a secret, whether one was set.
    previous: Any
    value: Any
    secret: bool


@dataclass(frozen=True)
class RecordedSave:
    """The audit record of one save of one document."""

    id: int
    document: DocumentName
    host: str | None
    #: ``None`` in the record of an earlier release.
    revision: int | None
    by: str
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
class SettingConflict:
    """A reviewed setting that somebody else changed since."""

    document: DocumentName
    host: str | None
    key: str
    #: What it is now; of a secret only whether it is set. ``None`` is a server without a value of
    #: its own.
    value: Any
    #: Who changed it last, and when. ``None`` where no record says so.
    by: str | None = None
    at: datetime | None = None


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
    """The fields that have a value, as the answer names them (``schemas.configuration``)."""
    fields = asdict(one)
    return {
        name: value for name, value in fields.items() if value is not None and name != leaves_out
    }

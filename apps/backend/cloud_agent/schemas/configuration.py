"""The published form of the configuration: the Settings pages, their values, saves and history."""

from __future__ import annotations

from collections.abc import Mapping  # noqa: TC003 — as below.
from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.domain.configuration import WHAT_NAMES_ONE, DocumentName, Edit, names_one
from cloud_agent.schemas.audit import AdminAuditActor  # noqa: TC001 — resolved at runtime.
from cloud_agent.schemas.hosts import HOST_NAME_PATTERN
from cloud_agent.setting_definition import (
    Setting,
    SettingGroup,
    SettingKind,
    SettingUnit,
    SettingValue,
)
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent.settings_pages.lease import LEASE_GROUPS
from cloud_agent.settings_pages.server import SERVER_GROUPS
from cloud_agent_shared.host_settings import AppliesTo, Consequence, HostSetting
from cloud_agent_shared.storable_fields import NO_NUL_PATTERN, DbBigint, StorableName

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cloud_agent.setting_definition import Ordered


class SettingChoice(BaseModel):
    """One text a setting takes, and its name on the admin pages."""

    value: str
    label: str
    consequence: str | None = Field(
        None, description="What follows from choosing it, said before it is saved."
    )


class SettingConsequence(BaseModel):
    """What follows from a change, said before it is saved. It has one trigger: to or when."""

    text: str | None = Field(None, description="Absent where the page writes it from count.")
    to: SettingValue | None = Field(None, description="The new value it follows from.")
    when: Literal["lowered", "changed", "set"] | None = Field(
        None,
        description="changed is a value that was set becoming another one, set any new value but "
        "empty.",
    )
    count: Literal["provider_links", "cloudlab_accounts", "github_tokens"] | None = Field(
        None,
        description="What the page counts to say how much a change affects: the accounts it "
        "unlinks, or the CloudLab accounts that need their token again and the users who connect "
        "GitHub again, unless they did so for the new address before.",
    )


class SettingDefinition(BaseModel):
    """One setting: its rules, and the words the admin pages show for it. Never a saved value."""

    document: Literal[
        "application", "servers", "server", "sandbox-archive", "compute", "autoscaling", "lease"
    ] = Field(..., description="The settings that are stored and saved together with it.")
    key: str = Field(..., description="Unique in its document.")
    label: str
    former_label: str | None = Field(
        None, description="The name the admin pages showed before, a search word."
    )
    search_words: str | None = Field(
        None, description="Its environment variable and more words that a search finds it by."
    )
    description: str | None = None
    guide: str | None = Field(
        None, description="The guide section that explains the setting, as page.md#section."
    )
    kind: SettingKind
    default: SettingValue | None = Field(
        None,
        description="What it is now, where default_from has a value. Absent where unset says what "
        "no value means.",
    )
    default_from: Literal["compute"] | None = Field(
        None,
        description="The document whose setting of the same key the default is. A save that changes "
        "both takes the new value. The default is stored when a save uses it, and stays then.",
    )
    unset: str | None = Field(
        None,
        description="What no value means where the service does not know the value, such as the "
        "number from the installation of a server.",
    )
    empty: str | None = Field(
        None,
        description='What an empty text means where the default is another one, such as "Any type".',
    )
    minimum: int | float | None = None
    maximum: int | float | None = None
    maximum_length: int | None = Field(None, description="Of a text, in characters.")
    minimum_bytes: int | None = Field(None, description="Of a secret, once it is set.")
    unit: SettingUnit | None = Field(
        None, description="The unit an amount is stored in; a plain count has none."
    )
    zero: str | None = Field(
        None, description='What 0 means where it is not an amount, such as "No limit".'
    )
    choices: list[SettingChoice] | None = Field(None, description="The only texts it takes.")
    refers_to: Literal["server", "ssh-key", "account", "server-setup"] | None = Field(
        None, description="What a text names; empty is any of them."
    )
    not_above: str | None = Field(
        None, description="Of an amount, the setting of the same page that it may not exceed."
    )
    comma_separated: bool = Field(False, description="A text of entries separated by commas.")
    ordered: bool = Field(False, description="Of such a text: the first entry is tried first.")
    entries: Literal["domain"] | None = Field(
        None,
        description="What each of the entries is; `*.` before a domain means its subdomains.",
    )
    when_empty: str | None = Field(
        None, description="What an empty text means, where that needs a warning."
    )
    multiline: bool = Field(False, description="A text of several lines.")
    secret: bool = Field(False, description="Write-only: its value is never read back.")
    sent_to: list[str] | None = Field(
        None,
        description="For a secret, the settings that say where it is sent; changing one needs the "
        "secret entered again, or cleared where the deployment mounts none.",
    )
    applies_to: AppliesTo | None = Field(
        None, description="What a change applies to, where it does not apply at once."
    )
    consequence: SettingConsequence | None = None
    costs: Literal[True] | None = Field(
        None,
        description="What cloud servers cost, or how many there are, follows from it: a list of "
        "what somebody else changed never folds it away.",
    )


class DocumentPlace(BaseModel):
    """A document of the configuration."""

    document: DocumentName
    host: str | None = Field(
        None,
        description="The server, for the document server. In a history also that of a lease, where "
        "the record names one.",
    )
    allocation_id: str | None = Field(None, description="The allocation, for the document lease.")


class SettingGroupView(BaseModel):
    """Settings shown together. Consecutive groups of one title are shown under it once."""

    title: str
    advanced: bool = Field(..., description="Tuning most deployments leave alone, shown folded.")
    when: list[dict[str, SettingValue]] = Field(
        ...,
        description="Alternatives, each naming settings of the group's own document and their values: the "
        "group is shown while one holds, and always when there is none.",
    )
    settings: list[SettingDefinition]


class SettingsPageView(BaseModel):
    """One page of Admin → Settings."""

    key: str = Field(..., description="Its address, /admin/settings/<key>.")
    title: str
    section: Literal["Service", "Work", "Infrastructure", "Administration"]
    groups: list[SettingGroupView]


class ServersUsing(BaseModel):
    """How far a saved value has reached the servers that are connected."""

    using: int = Field(..., description="Servers that say they use the value for every server.")
    online: int = Field(..., description="Servers that are connected.")
    not_yet: list[str] = Field(
        default_factory=list, description="Those that should use it and have not said so."
    )
    own: dict[str, int] = Field(
        default_factory=dict,
        description="Those with a value of their own, which wins, each with that value.",
    )


class DeploymentValue(BaseModel):
    """What the deployment itself has for a setting, outside of the saved settings."""

    value: str = Field(..., description="The value, or of a secret where it is.")
    source: str = Field(..., description="Where it is set, and how to use another one.")


class SettingState(BaseModel):
    """What a setting is now."""

    value: SettingValue | None = Field(
        default=None, description="The saved value or the default. Absent for a secret."
    )
    configured: bool | None = Field(default=None, description="Of a secret, whether it is set.")
    follows_default: bool | None = Field(
        default=None,
        description="Of a setting with default_from: it has no value of its own, so value is the "
        "default of now and changes with it.",
    )
    deployment: DeploymentValue | None = Field(
        default=None, description="What is used while nothing is saved, where that is not value."
    )
    read_only: str | None = Field(default=None, description="Why it cannot be changed now.")
    problem: str | None = Field(
        default=None,
        description="Why the stored value cannot be used; value is then the default.",
    )
    servers: ServersUsing | None = Field(default=None, description="For a setting of every server.")


class DocumentState(BaseModel):
    """The settings that are saved together, and the revision to save changes against."""

    revision: int
    settings: dict[str, SettingState] = Field(..., description="Every setting, by its key.")
    servers: ServersUsing | None = Field(
        default=None, description="For the sandbox archive, which servers use this revision."
    )


class MissingSetting(BaseModel):
    """The name of a setting that has no usable value."""

    key: str
    label: str


class SetupGroup(BaseModel):
    """The settings one feature needs."""

    key: str
    label: str
    required: bool = Field(..., description="Whether every deployment needs the feature.")
    configured: bool
    needs_setup: bool = Field(
        ..., description="Incomplete, and either required or started by setting a part of it."
    )
    missing: list[MissingSetting] = Field(..., description="Of the document application.")


class SetupState(BaseModel):
    """What the deployment still needs before its features work. Names only, never a value."""

    required: bool = Field(..., description="Whether something needs to be set up.")
    groups: list[SetupGroup]
    bootstrap_missing: list[MissingSetting] = Field(
        ..., description="Environment variables of the control plane, which no page can set."
    )


class ConfigurationResponse(BaseModel):
    """What administrators can configure, in the order the admin pages show it, and its values."""

    pages: list[SettingsPageView]
    server: list[SettingGroupView] = Field(
        ...,
        description="What the document server has besides a value of its own for each setting of "
        "every server, for the page of the server.",
    )
    lease: list[SettingGroupView] = Field(
        ..., description="What the document lease has, for the page of its server."
    )
    documents: dict[DocumentName, DocumentState] = Field(
        ...,
        description="All but server and lease: one server's values are in the answer of its pool, "
        "and those of its lease in the answer of the compute servers.",
    )
    setup: SetupState


class CutText(BaseModel):
    """A text of which the record holds only the start."""

    start: str
    length: int = Field(..., description="Of the whole text, in characters.")


class RecordedSetting(BaseModel):
    """What one save made of one setting."""

    key: str
    secret: bool = Field(
        ...,
        description="Then the values say only whether it was set: false and true is set, true and "
        "true replaced, true and false removed.",
    )
    previous: SettingValue | None = Field(
        ...,
        description="null is no value: the default, or on one server the value for every server and "
        "for its turns at once what unset of their definition says. It is also a value that was not "
        "recorded, as final says.",
    )
    value: SettingValue | None
    final: str | None = Field(
        None, description="Why previous cannot be saved again. null when it can."
    )
    previous_cut: CutText | None = Field(
        None,
        description="Where only the start of previous was recorded: by this, whoever still has the "
        "whole text can tell that it is that one.",
    )


class SettingChange(DocumentPlace, RecordedSetting):
    """A value that one setting got, and who gave it, from the audit trail."""

    value_final: str | None = Field(
        None, description="Why value cannot be saved again. null when it can."
    )
    value_cut: CutText | None = Field(None, description="Of value, as previous_cut of previous.")
    origin: Literal["save", "earlier", "unrecorded"] = Field(
        "save",
        description="save has a record, which says who and when. In the history of one setting, two "
        "values may have none. earlier was there before the first record: it was saved before "
        "changes were recorded, or came from the environment. unrecorded is in use although the "
        "last record says another value: its record was lost, or it came with an update or from "
        "the site files.",
    )
    elsewhere: str | None = Field(
        None,
        description="Of a value without a record: where changes of this setting are recorded that "
        "its history does not have.",
    )
    in_use: bool | None = Field(
        None,
        description="Whether it is the value now. Only the history of one setting says so.",
    )
    id: int | None = Field(None, description="Of the record, which all changes of a save share.")
    revision: int | None = Field(
        None, description="Of the document after the save. A record of an earlier release has none."
    )
    by: AdminAuditActor | None = None
    at: datetime | None = None
    note: str | None = None


class ConfigurationHistoryResponse(BaseModel):
    """Changes of the configuration, newest first."""

    changes: list[SettingChange]
    next_before: int | None = Field(
        None, description="Pass it as before for the changes that follow. null at the end."
    )


_SettingKey = Annotated[str, Field(min_length=1, max_length=128, pattern=NO_NUL_PATTERN)]


class DocumentChanges(BaseModel):
    """What a save changes in one document."""

    model_config = ConfigDict(extra="forbid")

    document: DocumentName
    host: str | None = Field(
        None,
        max_length=253,
        pattern=HOST_NAME_PATTERN,
        description="The server, for the document server and no other.",
    )
    allocation_id: str | None = Field(
        None,
        min_length=1,
        max_length=128,
        pattern=NO_NUL_PATTERN,
        description="The allocation, for the document lease and no other. It may have no server.",
    )
    reviewed_revision: DbBigint = Field(
        ..., ge=0, strict=True, description="The revision the changes were reviewed against."
    )
    reviewed: dict[_SettingKey, Annotated[DbBigint, Field(ge=0, strict=True)]] = Field(
        default_factory=dict,
        max_length=1000,
        description="The same of single settings of changes, for each that was reviewed at another "
        "revision.",
    )
    defaults_revision: DbBigint | None = Field(
        None,
        ge=0,
        strict=True,
        description="The revision of the document that default_from names, as its values were "
        "reviewed: the oldest, where that was at several. A save that stores one of these defaults without it is a conflict: one that "
        "turns auto-scaling on, changes its provider or returns such a setting to its default.",
    )
    changes: dict[_SettingKey, SettingValue | None] = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="The new value of each changed setting. null returns one to its default, or on "
        "one server to the value for every server, and its turns at once to what unset says.",
    )

    @model_validator(mode="after")
    def _names_its_document(self) -> Self:
        if not names_one(self.document, host=self.host, allocation_id=self.allocation_id):
            raise ValueError(WHAT_NAMES_ONE)
        return self

    @model_validator(mode="after")
    def _reviews_what_it_changes(self) -> Self:
        if not self.reviewed.keys() <= self.changes.keys():
            raise ValueError("reviewed names a setting that is not in changes")
        return self

    def edit(self) -> Edit:
        """The same, as the save takes it."""
        return Edit(
            self.document,
            self.changes,
            self.host or self.allocation_id,
            self.reviewed_revision,
            self.reviewed,
            self.defaults_revision,
        )


class SaveConfigurationRequest(BaseModel):
    """Changes to one or more documents, saved together or not at all."""

    model_config = ConfigDict(extra="forbid")

    note: StorableName | None = Field(
        None, max_length=300, description="Why, for the audit record of each document."
    )
    documents: list[DocumentChanges] = Field(..., min_length=1, max_length=10)

    @model_validator(mode="after")
    def _names_each_document_once(self) -> Self:
        if len({one.edit().place for one in self.documents}) < len(self.documents):
            raise ValueError("each document, server and lease goes into a save once")
        return self


class SavedDocumentView(DocumentPlace):
    """A document after a save."""

    revision: int
    changes: list[RecordedSetting] = Field(
        ...,
        description="What the save changed. A setting that already was what the save makes it is not "
        "among them: there is nothing to take back.",
    )


class SaveConfigurationResponse(BaseModel):
    """Every document of the save, with its revision now."""

    documents: list[SavedDocumentView]


class RefusedSetting(DocumentPlace):
    """A setting whose value cannot be saved, or the other half of a pair that does not fit."""

    key: str
    message: str


class RelatedChange(BaseModel):
    """A setting that somebody else changed, and that a setting of the save was reviewed with."""

    document: DocumentName = Field(
        ...,
        description="Another one than the setting's where the default was changed: what the save "
        "would store for the setting of the same key.",
    )
    key: str
    value: SettingValue = Field(..., description="What it is now: of a secret whether it is set.")
    by: str
    at: datetime
    previous: SettingValue | None = Field(
        None, description="What it was when it was reviewed: of a secret whether it was set."
    )


class ChangedSetting(DocumentPlace):
    """A setting of the save that somebody else changed since the review.

    A secret is one as well when somebody changed where it is sent. A save that leaves auto-scaling
    on has one when somebody changed any other setting of auto-scaling.
    """

    key: str
    value: SettingValue | None = Field(
        ...,
        description="What it is now, saved or default: of a secret whether it is set, and null on "
        "one server that has no value of its own.",
    )
    revision: int = Field(
        ...,
        description="The revision of the document that has this value: a save that keeps its own "
        "value names it for this setting under reviewed. The save's other settings of this document "
        "were compared up to it as well, so it holds for each that is not in this answer.",
    )
    by: str | None = Field(
        None,
        description="Who changed it. Absent when no record says so, and when only the settings under "
        "destinations or also_changed were changed.",
    )
    at: datetime | None = None
    destinations: list[RelatedChange] | None = Field(
        None,
        description="Of a secret, the settings that say where it is sent and that were changed. "
        "Those that the save sets itself are not among them.",
    )
    also_changed: list[RelatedChange] | None = Field(
        None,
        description="Of a save that leaves auto-scaling on, the other settings of auto-scaling that "
        "were changed, whether it is on first. They are named once, at the changed setting that was "
        "reviewed longest ago: at enabled, or else the first, among several. Also the defaults that the save would store, for auto-scaling "
        "that is turned on or changes its provider, and for a setting that returns to its default. "
        "Those that the save sets itself are not among them.",
    )
    defaults_revision: int | None = Field(
        None,
        description="Present where such a default was changed, or no record says whether one was: "
        "the revision of the defaults now. A save that takes them names it as defaults_revision.",
    )


class SettingsRefusedError(BaseModel):
    """Nothing was saved: every setting that needs a change, of every document."""

    type: Literal["settings_refused"]
    message: str
    settings: list[RefusedSetting]


class ConfigurationChangedError(BaseModel):
    """Nothing was saved: what somebody else changed since the review."""

    type: Literal["configuration_changed"]
    message: str
    settings: list[ChangedSetting]


class SettingsRefusedDetail(BaseModel):
    """The typed envelope of the refusal."""

    error: SettingsRefusedError


class ConfigurationChangedDetail(BaseModel):
    """The typed envelope of the conflict."""

    error: ConfigurationChangedError


class SettingsRefusedAnswer(BaseModel):
    """The body of the 422 answer."""

    detail: SettingsRefusedDetail


class ConfigurationChangedAnswer(BaseModel):
    """The body of the 409 answer."""

    detail: ConfigurationChangedDetail


def _consequence(consequence: Consequence | None) -> SettingConsequence | None:
    if consequence is None:
        return None
    return SettingConsequence(
        text=consequence.text or None,
        to=consequence.to,
        when=consequence.when,
        count=consequence.count,
    )


def _application_rules(setting: Setting) -> dict[str, Any]:
    """What only an application setting has; the servers' settings are all numbers."""
    choices = [
        SettingChoice(value=value, label=name, consequence=setting.on_choice.get(value))
        for value, name in setting.choices.items()
    ]
    return {
        "default_from": setting.default_from,
        "maximum_length": setting.length_limit if setting.kind == "string" else None,
        "minimum_bytes": setting.minimum_bytes or None,
        "choices": choices or None,
        "refers_to": setting.refers_to,
        "comma_separated": setting.comma_separated,
        "ordered": setting.ordered,
        "entries": setting.entries,
        "when_empty": setting.when_empty or None,
        "multiline": setting.multiline,
        "secret": setting.secret,
        "costs": setting.costs or None,
        "sent_to": list(setting.sent_to) or None,
    }


def _search_words(setting: Setting | HostSetting) -> str | None:
    more = setting.search_words if isinstance(setting, Setting) else ""
    return " ".join(filter(None, (setting.env, more))) or None


def default_now(
    setting: Setting | HostSetting, documents: Mapping[DocumentName, DocumentState]
) -> SettingValue:
    """What a setting is until it is saved: its own default, or what another document has now."""
    source = setting.default_from if isinstance(setting, Setting) else None
    if source is None or source not in documents:
        return setting.default
    value = documents[source].settings[setting.key].value
    return setting.default if value is None else value


def _definition(
    setting: Setting | HostSetting,
    documents: Mapping[DocumentName, DocumentState],
    ordered: Iterable[Ordered],
) -> SettingDefinition:
    unset = setting.unset or None if isinstance(setting, Setting) else None
    return SettingDefinition(
        document=setting.document,
        key=setting.key,
        label=setting.label,
        former_label=setting.former_label or None,
        search_words=_search_words(setting),
        description=setting.description or None,
        guide=setting.guide or None,
        kind="integer" if isinstance(setting, HostSetting) else setting.kind,
        default=None if unset else default_now(setting, documents),
        unset=unset,
        empty=setting.empty or None if isinstance(setting, Setting) else None,
        minimum=setting.minimum,
        maximum=setting.maximum,
        unit=None if setting.unit == "count" else setting.unit,
        zero=setting.zero or None,
        not_above=next((pair.larger for pair in ordered if pair.smaller == setting.key), None),
        applies_to=setting.applies_to,
        consequence=_consequence(setting.consequence),
        **(_application_rules(setting) if isinstance(setting, Setting) else {}),
    )


def _groups(
    groups: Iterable[SettingGroup],
    documents: Mapping[DocumentName, DocumentState],
    ordered: tuple[Ordered, ...] = (),
) -> list[SettingGroupView]:
    return [
        SettingGroupView(
            title=group.title,
            advanced=group.advanced,
            when=[dict(alternative) for alternative in group.when],
            settings=[_definition(setting, documents, ordered) for setting in group.settings],
        )
        for group in groups
    ]


def server_groups() -> list[SettingGroupView]:
    """What one server has besides its own values of the settings of every server."""
    return _groups(SERVER_GROUPS, {})


def lease_groups() -> list[SettingGroupView]:
    """The settings of a lease, as the page of its server shows them."""
    return _groups(LEASE_GROUPS, {})


def settings_pages(
    documents: Mapping[DocumentName, DocumentState] | None = None,
) -> list[SettingsPageView]:
    """Every page with its groups and settings, as the admin pages show them.

    ``documents`` is what they hold now, for the defaults that are settings themselves.
    """
    return [
        SettingsPageView(
            key=page.key,
            title=page.title,
            section=page.section,
            groups=_groups(page.groups, documents or {}, page.ordered),
        )
        for page in SETTINGS_PAGES
    ]

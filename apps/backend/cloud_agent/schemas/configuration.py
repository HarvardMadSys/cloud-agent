"""The published form of the Settings pages: every setting with its place, rules and words."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from cloud_agent.setting_definition import Setting, SettingKind, SettingUnit, SettingValue
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent_shared.host_settings import AppliesTo, Consequence, HostSetting


class SettingChoice(BaseModel):
    """One text a setting takes, and its name on the admin pages."""

    value: str
    label: str


class SettingConsequence(BaseModel):
    """What follows from a change, said before it is saved. It has one trigger: to or when."""

    text: str | None = Field(None, description="Absent where the page writes it from count.")
    to: SettingValue | None = Field(None, description="The new value it follows from.")
    when: Literal["lowered", "changed"] | None = Field(
        None, description="changed is a value that was set becoming another one."
    )
    count: Literal["provider_links"] | None = Field(
        None, description="What the page counts to say how much a change affects."
    )


class SettingDefinition(BaseModel):
    """One setting: its rules, and the words the admin pages show for it. Never a saved value."""

    document: Literal["application", "servers"] = Field(
        ..., description="The settings that are stored and saved together with it."
    )
    key: str = Field(..., description="Unique in its document.")
    label: str
    former_label: str | None = Field(
        None, description="The name the admin pages showed before, a search word."
    )
    description: str | None = None
    guide: str | None = Field(
        None, description="The guide section that explains the setting, as page.md#section."
    )
    kind: SettingKind
    default: SettingValue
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
    comma_separated: bool = Field(False, description="A text of entries separated by commas.")
    multiline: bool = Field(False, description="A text of several lines.")
    secret: bool = Field(False, description="Write-only: its value is never read back.")
    sent_to: list[str] | None = Field(
        None,
        description="For a secret, the settings that say where it is sent; changing one needs the "
        "secret entered again or cleared.",
    )
    applies_to: AppliesTo | None = Field(
        None, description="What a change applies to, where it does not apply at once."
    )
    consequence: SettingConsequence | None = None


class SettingGroupView(BaseModel):
    """Settings shown together. Consecutive groups of one title are shown under it once."""

    title: str
    advanced: bool = Field(..., description="Tuning most deployments leave alone, shown folded.")
    when: list[dict[str, SettingValue]] = Field(
        ...,
        description="Alternatives, each naming application settings and their values: the group is "
        "shown while one holds, and always when there is none.",
    )
    settings: list[SettingDefinition]


class SettingsPageView(BaseModel):
    """One page of Admin → Settings."""

    key: str = Field(..., description="Its address, /admin/settings/<key>.")
    title: str
    section: Literal["Service", "Work", "Infrastructure", "Administration"]
    groups: list[SettingGroupView]


class ConfigurationResponse(BaseModel):
    """What administrators can configure, in the order the admin pages show it."""

    pages: list[SettingsPageView]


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
    choices = [SettingChoice(value=value, label=name) for value, name in setting.choices.items()]
    return {
        "maximum_length": setting.length_limit if setting.kind == "string" else None,
        "minimum_bytes": setting.minimum_bytes or None,
        "choices": choices or None,
        "comma_separated": setting.comma_separated,
        "multiline": setting.multiline,
        "secret": setting.secret,
        "sent_to": list(setting.sent_to) or None,
    }


def _definition(setting: Setting | HostSetting) -> SettingDefinition:
    return SettingDefinition(
        document=setting.document,
        key=setting.key,
        label=setting.label,
        former_label=setting.former_label or None,
        description=setting.description or None,
        guide=setting.guide or None,
        kind="integer" if isinstance(setting, HostSetting) else setting.kind,
        default=setting.default,
        minimum=setting.minimum,
        maximum=setting.maximum,
        unit=None if setting.unit == "count" else setting.unit,
        zero=setting.zero or None,
        applies_to=setting.applies_to,
        consequence=_consequence(setting.consequence),
        **(_application_rules(setting) if isinstance(setting, Setting) else {}),
    )


def settings_pages() -> list[SettingsPageView]:
    """Every page with its groups and settings, as the admin pages show them."""
    return [
        SettingsPageView(
            key=page.key,
            title=page.title,
            section=page.section,
            groups=[
                SettingGroupView(
                    title=group.title,
                    advanced=group.advanced,
                    when=[dict(alternative) for alternative in group.when],
                    settings=[_definition(setting) for setting in group.settings],
                )
                for group in page.groups
            ],
        )
        for page in SETTINGS_PAGES
    ]

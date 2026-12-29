"""Administrative host-pool views, placement, drain fences, and runtime settings."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StrictInt, field_validator

from cloud_agent.schemas.capacity_protocol import (
    AgentHostCapacity,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.host_settings import (
    HOST_SETTINGS,
    MAX_SETTINGS_KEYS,
    SettingScope,
    SettingUnit,
    validate_admin_change,
)
from cloud_agent_shared.shared_protocol import (
    HOST_CONCURRENCY_MAX_SLOTS,
    HOST_CONCURRENCY_MIN_SLOTS,
)


class AgentRunnerHost(BaseModel):
    """One machine in the agent runner pool."""

    host: str
    active: bool
    first_seen_at: datetime
    last_seen_at: datetime
    seconds_since_seen: float = Field(
        ..., description="Age of the host's last heartbeat, by the server's clock."
    )
    status: str = Field(
        "online",
        description="enrolling, online, draining, disabled or offline; only online takes claims.",
    )
    enrolled: bool = Field(
        False, description="Whether this host holds a live credential issued by enrollment."
    )
    labels: dict[str, Any] = Field(default_factory=dict)
    capabilities: list[str] = Field(
        default_factory=list,
        description="What this machine can run. A job may only go to a host declaring all of it.",
    )
    slots_total: int | None = Field(
        None,
        description=("The concurrency limit this host says it is serving. Null means unmetered."),
    )
    slots_used: int = Field(
        0, description="Turns and environment runs currently holding one of this host's slots."
    )
    slots_desired: int | None = Field(
        None,
        description="Turns at once an operator asked this host to run; null is its own default.",
    )
    launch_error: str | None = Field(
        None,
        description="Why this host claims nothing despite having room; null means not reported.",
    )
    new_sandbox_error: str | None = Field(
        None,
        description=(
            "Why this host takes only turns of sandboxes it holds; null when it takes new ones too."
        ),
    )
    runner_version: str | None = None
    sandbox_manager_url: str | None = Field(
        None,
        description="Where this host's sandbox manager listens, as the control plane reaches it.",
    )
    last_heartbeat_at: datetime | None = None
    drain_fence_token: UUID | None = Field(
        None,
        repr=False,
        description="Owner of an automated deployment drain, kept after release as a receipt.",
    )
    drain_fence_status_before: Literal["online", "draining"] | None = Field(
        None,
        description="Host status immediately before the current drain-fence token was acquired.",
    )
    drain_fence_active: bool = Field(
        False, description="Whether the recorded deployment fence owns a draining host now."
    )
    drain_fence_epoch: UUID = Field(
        ...,
        description="Compare-and-swap generation, rotated by every change that matters to a drain.",
    )
    removal_pending: bool = Field(
        False, description="Whether an operator's Remove waits for this host's running work."
    )
    removal_moves_out: bool = Field(
        False, description="Whether that Remove also moves the host's sandboxes to other hosts."
    )
    sandboxes_left: int | None = Field(
        None, description="Sandboxes the removal can still move out; null otherwise."
    )
    sandboxes_unmovable: int | None = Field(
        None,
        description="Sandboxes that can never move and stay on the removed host; null otherwise.",
    )
    removal_leaves_unmoved: bool = Field(
        False,
        description="Whether the administrator agreed to leave them. Without it they hold the removal.",
    )
    sandbox_runtime: str | None = Field(
        None,
        description="Attested container runtime; '' is shared-kernel runc, null never reported.",
    )
    sandbox_image_digest: str | None = Field(
        None, description="Digest of the sandbox image this host launches, as last reported."
    )
    runtime_versions: dict[str, str] | None = Field(
        None, description="The default CLI version per runtime id."
    )
    runtime_versions_available: dict[str, list[str]] | None = Field(
        None, description="Every CLI version this host's image holds per runtime id, default first."
    )
    capacity_epoch: str | None = Field(
        None, description="Generation of this host's capacity data; re-enrollment rotates it."
    )
    capacity: AgentHostCapacity | None = Field(
        None,
        description="The last accepted observation; null means none ever arrived, not an idle machine.",
    )
    settings_desired: dict[str, int] = Field(
        default_factory=dict,
        description="Runtime settings set for this server, which win over the global values.",
    )
    settings_revision: int = Field(
        0,
        description="Raised by one with each change of `settings_desired` or of the turns at once.",
    )
    settings_applied: dict[str, int | float] | None = Field(
        None, description="Settings the host last reported applying; null means not reported."
    )
    settings_local: dict[str, int | float] | None = Field(
        None, description="The host's bootstrap environment values, for diagnostics."
    )
    sandbox_archive_settings_applied_revision: StrictInt | None = Field(
        None,
        ge=0,
        description="Archive policy revision the host confirmed; null means not synchronized yet.",
    )
    untrusted_without_disk_quota: bool = Field(
        False, description="A recommendation only: Kata work here has no writable-layer quota."
    )


class AcquireHostDrainFenceRequest(BaseModel):
    """Atomically replace the expected drain owner with a new opaque owner."""

    expected_fence_token: UUID | None = Field(..., repr=False)
    expected_fence_epoch: UUID = Field(
        ...,
        repr=False,
        description="From the latest host snapshot; stale if drain-relevant state changed since.",
    )
    fence_token: UUID = Field(..., repr=False)

    @field_validator("expected_fence_epoch", mode="before")
    @classmethod
    def expected_epoch_is_canonical(cls, value: object) -> object:
        """Reject alternate UUID spellings so persisted CAS intent is byte-stable."""
        if isinstance(value, UUID) or not isinstance(value, str):
            return value
        try:
            parsed = UUID(value)
        except ValueError:
            return value
        if str(parsed) != value:
            raise ValueError("expected_fence_epoch must be a canonical UUID")
        return parsed


class ReleaseHostDrainFenceRequest(BaseModel):
    """Release only the automated drain owned by this opaque token."""

    fence_token: UUID = Field(..., repr=False)


class HostSettingDefinition(BaseModel):
    """One runtime setting an admin may set, with its unit and bounds."""

    key: str
    env: str = Field(
        ..., description="The host environment variable a host's first complete heartbeat imports."
    )
    label: str
    former_label: str | None = Field(
        None, description="The name the admin pages showed before, a search word."
    )
    description: str
    guide: str = Field(
        ..., description="The guide section that explains the setting, as page.md#section."
    )
    unit: SettingUnit
    default: int = Field(..., description="Built-in value when no admin override is set.")
    minimum: int
    maximum: int
    scope: SettingScope = Field(..., description="Which host process applies it.")


def host_setting_definitions() -> list[HostSettingDefinition]:
    """Every runtime setting an admin may set, in the order the page lists them."""
    return [
        HostSettingDefinition(
            key=setting.key,
            env=setting.env,
            label=setting.label,
            former_label=setting.former_label or None,
            description=setting.description,
            guide=setting.guide,
            unit=setting.unit,
            default=setting.default,
            minimum=setting.minimum,
            maximum=setting.maximum,
            scope=setting.scope,
        )
        for setting in HOST_SETTINGS
    ]


class ListAgentRunnerHostsResponse(BaseModel):
    """Runner pool, new-chat placement, and selected CLI versions."""

    execution_profile: str = Field(
        "untrusted-kata-v1",
        description="Server-owned policy for new chats; used to show eligible servers in admin.",
    )
    hosts: list[AgentRunnerHost]
    active_host: str | None = Field(
        None,
        description="The only host for chats without a sandbox, or null for any claimable one.",
    )
    runtime_versions: dict[str, str] = Field(
        default_factory=dict, description="The deployment's chosen CLI version per runtime id."
    )
    host_settings: dict[str, int] = Field(
        default_factory=dict, description="Runtime settings set for every server."
    )
    host_settings_revision: int = Field(
        0, description="Raised by one with each change of `host_settings` or `active_host`."
    )
    host_setting_definitions: list[HostSettingDefinition] = Field(
        default_factory=list,
        description="Every runtime setting an admin may set, with its unit and bounds.",
    )
    observed_at: datetime | None = Field(
        None, description="When the database answered this read, by its own clock."
    )


class SetActiveAgentRunnerHostRequest(BaseModel):
    """Pin new-chat placement to one host, or unpin with ``null``."""

    host: str | None = Field(
        None, max_length=253, description="A host in the pool, or null to unpin."
    )


class SetRuntimeVersionRequest(BaseModel):
    """Choose the CLI version this deployment runs for one runtime."""

    runtime: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Runtime id, as the registry knows it (e.g. 'claude-code').",
    )
    version: str | None = Field(
        None,
        max_length=128,
        description="A version some host offers, or null for the image default. Applies to new threads.",
    )


class SetHostSlotsRequest(BaseModel):
    """Ask one host to run this many turns at once, or with ``null`` its default."""

    slots: int | None = Field(
        None,
        ge=HOST_CONCURRENCY_MIN_SLOTS,
        le=HOST_CONCURRENCY_MAX_SLOTS,
        description="At least two, because a fork runs beside its parent. Null is the host's default.",
    )


class SetHostSettingsRequest(BaseModel):
    """Set or clear runtime settings, for every server or for one."""

    settings: dict[str, StrictInt | None] = Field(
        ...,
        min_length=1,
        max_length=MAX_SETTINGS_KEYS,
        description="The settings to change, by key; null clears one. Settings not named are kept.",
    )

    @field_validator("settings")
    @classmethod
    def _known_and_in_bounds(cls, value: dict[str, int | None]) -> dict[str, int | None]:
        return validate_admin_change(value)

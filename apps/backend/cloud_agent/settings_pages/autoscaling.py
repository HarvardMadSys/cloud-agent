"""Settings → Auto-scaling: the pool of cloud servers that grows and shrinks with demand."""

from __future__ import annotations

from dataclasses import replace

from cloud_agent.domain.compute_forms import (
    EXTENDS_FROM_THE_REQUEST,
    POOL,
    POOL_GROUP,
    POOL_PARAMETERS,
)
from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage
from cloud_agent.settings_pages.servers import PAGE as SERVERS
from cloud_agent_shared.host_settings import Consequence

_CLOUDLAB = ({"provider_id": "cloudlab"},)
_CHAMELEON = ({"provider_id": "chameleon"},)


def _as_new_servers(provider: str, *paths: str) -> tuple[Setting, ...]:
    """What the pool asks the provider for. The default is what new servers of that one start from."""
    declared = {
        setting.key: setting
        for group in SERVERS.groups
        for setting in group.settings
        if isinstance(setting, Setting)
    }
    return tuple(
        replace(declared[f"{provider}.{path}"], document="autoscaling", default_from="compute")
        for path in paths
    )


PAGE = SettingsPage(
    key="auto-scaling",
    title="Auto-scaling",
    section="Infrastructure",
    groups=(
        SettingGroup(
            "Pool",
            (
                POOL.setting(
                    "enabled",
                    "Auto-scaling",
                    former_label="Enable CloudLab auto-scaling",
                    search_words="Chameleon",
                    applies_to=None,
                    description=(
                        "Adds and removes cloud servers with demand. It never touches servers you "
                        "add yourself."
                    ),
                    consequence=Consequence("Servers already added keep running.", to=False),
                    costs=True,
                ),
                POOL.setting(
                    "provider_id",
                    "Provider",
                    applies_to=None,
                    # Every provider that servers can be rented from, also one without an account or an
                    # API address: a save that needs it says so.
                    choices={"cloudlab": "CloudLab", "chameleon": "Chameleon"},
                    costs=True,
                ),
                POOL.setting(
                    "connection_id",
                    "Account",
                    former_label="Verified CloudLab account",
                    search_words="Chameleon",
                    applies_to=None,
                    refers_to="account",
                    costs=True,
                ),
                POOL.setting(
                    "min_hosts",
                    "Fewest servers",
                    former_label="Minimum hosts",
                    applies_to=None,
                    costs=True,
                ),
                POOL.setting(
                    "max_hosts",
                    "Most servers",
                    former_label="Maximum hosts",
                    applies_to=None,
                    costs=True,
                ),
                POOL.setting(
                    "scale_down_enabled",
                    "Remove idle servers",
                    former_label="Allow guarded scale-down",
                    applies_to=None,
                    description="Only idle servers the pool added are removed.",
                    costs=True,
                ),
            ),
        ),
        SettingGroup(
            "Timing",
            (
                POOL.setting(
                    "scale_up_sustain_seconds",
                    "Add a server after waiting",
                    former_label="Scale-up sustain (seconds)",
                    applies_to=None,
                    unit="seconds",
                    description="Turns must have waited this long before a server is added.",
                    costs=True,
                ),
                POOL.setting(
                    "scale_down_idle_seconds",
                    "Remove a server after idle",
                    former_label="Scale-down idle (seconds)",
                    applies_to=None,
                    unit="seconds",
                    costs=True,
                ),
                POOL.setting(
                    "cooldown_seconds",
                    "Wait between decisions",
                    former_label="Decision cooldown (seconds)",
                    applies_to=None,
                    unit="seconds",
                    costs=True,
                ),
            ),
        ),
        SettingGroup(
            "Lease renewal",
            (
                POOL.setting(
                    "renewal_policy.enabled",
                    "Renew automatically",
                    former_label="Request renewal automatically",
                    applies_to=None,
                    description=(
                        "A server the pool added is not moved to a new node when its renewal is "
                        "refused."
                    ),
                    costs=True,
                ),
                POOL.setting(
                    "renewal_policy.reason",
                    "Reason given",
                    former_label="Renewal reason",
                    applies_to=None,
                ),
                POOL.setting(
                    "renewal_policy.renew_before_seconds",
                    "Ask before the end",
                    former_label="Request before expiry (minutes)",
                    applies_to=None,
                    unit="seconds",
                    description="Longer than Refuse sandboxes before the end.",
                ),
                POOL.setting(
                    "renewal_policy.extend_to_horizon_seconds",
                    "Extend by",
                    former_label="Extend ahead of now (minutes)",
                    applies_to=None,
                    unit="seconds",
                    description=f"{EXTENDS_FROM_THE_REQUEST} Longer than Ask before the end.",
                    costs=True,
                ),
                POOL.setting(
                    "renewal_policy.move_out_before_seconds",
                    "Move sandboxes before the end",
                    former_label="Move sandboxes to other servers before expiry (minutes)",
                    applies_to=None,
                    unit="seconds",
                    zero="Never",
                ),
                POOL.setting(
                    "renewal_policy.stop_new_groups_before_seconds",
                    "Refuse sandboxes before the end",
                    former_label="Stop new sandboxes before expiry (minutes)",
                    applies_to=None,
                    unit="seconds",
                    description="Shorter than Ask before the end.",
                ),
                POOL.setting(
                    "renewal_policy.stop_claims_before_seconds",
                    "Refuse turns before the end",
                    former_label="Stop all new turns before expiry (minutes)",
                    applies_to=None,
                    unit="seconds",
                    description="Not longer than Refuse sandboxes before the end.",
                ),
            ),
        ),
        SettingGroup(
            "Hardware",
            (
                *_as_new_servers("cloudlab", "node_types", "project"),
                Setting(
                    POOL_GROUP,
                    "Project group",
                    document="autoscaling",
                    default="",
                    maximum_length=128,
                    applies_to="New servers",
                ),
                *_as_new_servers("cloudlab", "duration", "ssh_username"),
            ),
            when=_CLOUDLAB,
        ),
        SettingGroup(
            "Hardware",
            _as_new_servers(
                "chameleon",
                "node_types",
                "duration",
                "ssh_username",
                "image",
                "flavor",
                "network",
                "public_network",
            ),
            when=_CHAMELEON,
        ),
        SettingGroup(
            "Template",
            (
                *_as_new_servers(
                    "cloudlab", "profile_project", "profile_name", "node_type_binding"
                ),
                Setting(
                    POOL_PARAMETERS,
                    "Parameters",
                    former_label="Profile parameters (JSON object)",
                    document="autoscaling",
                    default="{}",
                    description="A JSON object with a value for each parameter of the template.",
                    multiline=True,
                    maximum_length=65536,
                    applies_to="New servers",
                ),
            ),
            advanced=True,
            when=_CLOUDLAB,
        ),
        SettingGroup(
            "Template",
            (
                POOL.setting(
                    "deployment_profiles",
                    "Server setups",
                    former_label="Deployment profiles",
                    refers_to="server-setup",
                    description="Each server running at once needs its own.",
                ),
                POOL.setting("sandbox_storage_path", "Sandbox storage path"),
            ),
            advanced=True,
        ),
    ),
)

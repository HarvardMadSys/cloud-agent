"""Settings → Auto-scaling: the pool of cloud servers that grows and shrinks with demand."""

from __future__ import annotations

from cloud_agent.domain.compute_forms import CHAMELEON, CLOUDLAB, POOL, POOL_PARAMETERS
from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage
from cloud_agent_shared.host_settings import Consequence

_CLOUDLAB = ({"provider_id": "cloudlab"},)
_CHAMELEON = ({"provider_id": "chameleon"},)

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
                    applies_to=None,
                    description=(
                        "Adds and removes cloud servers with demand. It never touches servers you "
                        "add yourself."
                    ),
                    consequence=Consequence("Servers already added keep running.", to=False),
                ),
                POOL.setting(
                    "provider_id",
                    "Provider",
                    applies_to=None,
                    choices={"cloudlab": "CloudLab", "chameleon": "Chameleon"},
                ),
                POOL.setting("connection_id", "Account", applies_to=None, refers_to="account"),
                POOL.setting("min_hosts", "Fewest servers", applies_to=None),
                POOL.setting("max_hosts", "Most servers", applies_to=None),
                POOL.setting(
                    "scale_down_enabled",
                    "Remove idle servers",
                    applies_to=None,
                    description="Only idle servers the pool added are removed.",
                ),
            ),
        ),
        SettingGroup(
            "Timing",
            (
                POOL.setting(
                    "scale_up_sustain_seconds",
                    "Add a server after waiting",
                    applies_to=None,
                    unit="seconds",
                    description="Turns must have waited this long before a server is added.",
                ),
                POOL.setting(
                    "scale_down_idle_seconds",
                    "Remove a server after idle",
                    applies_to=None,
                    unit="seconds",
                ),
                POOL.setting(
                    "cooldown_seconds", "Wait between decisions", applies_to=None, unit="seconds"
                ),
            ),
        ),
        SettingGroup(
            "Lease renewal",
            (
                POOL.setting("renewal_policy.enabled", "Renew automatically", applies_to=None),
                POOL.setting("renewal_policy.reason", "Reason given", applies_to=None),
                POOL.setting(
                    "renewal_policy.renew_before_seconds",
                    "Ask before the end",
                    applies_to=None,
                    unit="seconds",
                ),
                POOL.setting(
                    "renewal_policy.extend_to_horizon_seconds",
                    "Extend by",
                    applies_to=None,
                    unit="seconds",
                ),
                POOL.setting(
                    "renewal_policy.move_out_before_seconds",
                    "Move sandboxes before the end",
                    applies_to=None,
                    unit="seconds",
                    zero="Never",
                ),
                POOL.setting(
                    "renewal_policy.stop_new_groups_before_seconds",
                    "Refuse sandboxes before the end",
                    applies_to=None,
                    unit="seconds",
                ),
                POOL.setting(
                    "renewal_policy.stop_claims_before_seconds",
                    "Refuse turns before the end",
                    applies_to=None,
                    unit="seconds",
                ),
            ),
        ),
        SettingGroup(
            "Hardware",
            (
                CLOUDLAB.setting(
                    "node_types",
                    "Node types, in order",
                    key="configuration.node_types",
                    document="autoscaling",
                    description="Order matters: the first type with a free node is taken.",
                ),
                CLOUDLAB.setting(
                    "duration",
                    "Lease length",
                    key="configuration.duration",
                    document="autoscaling",
                    unit="hours",
                ),
                CLOUDLAB.setting(
                    "ssh_username",
                    "SSH user",
                    key="configuration.ssh_username",
                    document="autoscaling",
                ),
            ),
        ),
        SettingGroup(
            "Hardware",
            (
                CLOUDLAB.setting(
                    "project", "Project", key="configuration.project", document="autoscaling"
                ),
                Setting(
                    "configuration.group",
                    "Project group",
                    document="autoscaling",
                    default="",
                    maximum_length=128,
                    applies_to="New servers",
                ),
            ),
            when=_CLOUDLAB,
        ),
        SettingGroup(
            "Hardware",
            tuple(
                CHAMELEON.setting(path, label, key=f"configuration.{path}", document="autoscaling")
                for path, label in (
                    ("image", "Image"),
                    ("flavor", "Flavor"),
                    ("network", "Network"),
                    ("public_network", "Floating IP network"),
                )
            ),
            when=_CHAMELEON,
        ),
        SettingGroup(
            "Template",
            (
                CLOUDLAB.setting(
                    "profile_project",
                    "Template project",
                    key="configuration.profile_project",
                    document="autoscaling",
                ),
                CLOUDLAB.setting(
                    "profile_name",
                    "Template name",
                    key="configuration.profile_name",
                    document="autoscaling",
                ),
                CLOUDLAB.setting(
                    "node_type_binding",
                    "Node type parameter",
                    key="configuration.node_type_binding",
                    document="autoscaling",
                ),
                Setting(
                    POOL_PARAMETERS,
                    "Parameters",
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
                    refers_to="server-setup",
                    description="Each server running at once needs its own.",
                ),
                POOL.setting("sandbox_storage_path", "Sandbox storage path"),
            ),
            advanced=True,
        ),
    ),
)

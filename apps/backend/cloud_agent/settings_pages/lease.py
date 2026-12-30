"""The lease of one allocation: the settings on its server's own page, not among Settings."""

from __future__ import annotations

from cloud_agent.domain.compute_forms import EXTENDS_FROM_THE_REQUEST, LEASE
from cloud_agent.setting_definition import Setting, SettingGroup
from cloud_agent_shared.host_settings import Consequence

LEASE_GROUPS = (
    SettingGroup(
        "Renewal",
        (
            LEASE.setting(
                "management_mode",
                "This deployment",
                applies_to=None,
                choices={"observe": "Watches the lease", "manage": "Manages the lease"},
                on_choice={
                    "manage": (
                        "You authorize lifecycle management of this entire allocation and all its "
                        "nodes, including renewal and release after dependency checks."
                    ),
                    "observe": "The lease is no longer renewed, replaced or released from here.",
                },
                description="Only a lease it manages is renewed, replaced or released here.",
            ),
            LEASE.setting(
                "enabled",
                "Renew automatically",
                applies_to=None,
                consequence=Consequence("Requests already sent still complete.", to=False),
            ),
            LEASE.setting("reason", "Reason given", applies_to=None),
            LEASE.setting(
                "renew_before_seconds",
                "Ask before the end",
                applies_to=None,
                unit="seconds",
                description="Longer than Refuse sandboxes before the end.",
            ),
            LEASE.setting(
                "extend_to_horizon_seconds",
                "Extend by",
                applies_to=None,
                unit="seconds",
                description=f"{EXTENDS_FROM_THE_REQUEST} Longer than Ask before the end.",
            ),
            LEASE.setting(
                "stop_new_groups_before_seconds",
                "Refuse sandboxes before the end",
                applies_to=None,
                unit="seconds",
                description="Shorter than Ask before the end.",
            ),
            LEASE.setting(
                "stop_claims_before_seconds",
                "Refuse turns before the end",
                applies_to=None,
                unit="seconds",
                description="Not longer than Refuse sandboxes before the end.",
            ),
        ),
    ),
    SettingGroup(
        "Renewal",
        (
            LEASE.setting(
                "move_out_before_seconds",
                "Move sandboxes before the end",
                applies_to=None,
                unit="seconds",
                zero="Never",
            ),
        ),
        when=({"rotation_enabled": False},),
    ),
    SettingGroup(
        "Replacement",
        (
            LEASE.setting(
                "rotation_enabled",
                "Replace the node",
                applies_to=None,
                description=(
                    "When a renewal is refused or the node gets old. Sandboxes move together, "
                    "and new turns wait until the server has moved."
                ),
            ),
        ),
    ),
    SettingGroup(
        "Replacement",
        (
            LEASE.setting(
                "max_node_age_seconds", "Replace a node after", applies_to=None, unit="seconds"
            ),
        ),
        when=({"rotation_enabled": True},),
    ),
    # Replacing the server by hand uses these too, so they show whether it is replaced by itself.
    SettingGroup(
        "Replacement",
        (
            LEASE.setting(
                "node_types",
                "Node types, in order",
                applies_to=None,
                description="Order matters: the first type with a free node is taken.",
            ),
            LEASE.setting("node_type_binding", "Node type parameter", applies_to=None),
        ),
    ),
)

#: Every setting of the document ``lease``, by its key.
LEASE_SETTINGS = {
    setting.key: setting
    for group in LEASE_GROUPS
    for setting in group.settings
    if isinstance(setting, Setting)
}

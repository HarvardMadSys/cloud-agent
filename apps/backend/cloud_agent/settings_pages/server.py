"""What one server has besides its own values of the settings of every server.

On that server's own page, not among Settings.
"""

from __future__ import annotations

from cloud_agent.setting_definition import Setting, SettingGroup
from cloud_agent_shared.host_settings import Consequence
from cloud_agent_shared.shared_protocol import (
    HOST_CONCURRENCY_MAX_SLOTS,
    HOST_CONCURRENCY_MIN_SLOTS,
)

SERVER_GROUPS = (
    SettingGroup(
        "Capacity",
        (
            Setting(
                "slots",
                "Turns at once",
                document="server",
                default=0,
                unset="The number from its installation",
                minimum=HOST_CONCURRENCY_MIN_SLOTS,
                maximum=HOST_CONCURRENCY_MAX_SLOTS,
                hint=(
                    f"Use a whole number from {HOST_CONCURRENCY_MIN_SLOTS} through "
                    f"{HOST_CONCURRENCY_MAX_SLOTS}."
                ),
                applies_to="New turns",
                consequence=Consequence("Turns above the new limit finish first.", when="lowered"),
            ),
        ),
    ),
)

#: Every setting only the document ``server`` has, by its key.
SERVER_SETTINGS = {setting.key: setting for group in SERVER_GROUPS for setting in group.settings}

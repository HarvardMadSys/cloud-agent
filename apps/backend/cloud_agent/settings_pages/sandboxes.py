"""Settings → Sandboxes: what a new sandbox gets, and the limits every server keeps."""

from __future__ import annotations

from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY, Consequence, HostSetting


def _server_settings(*keys: str) -> tuple[HostSetting, ...]:
    """Settings of every server, which ``cloud_agent_shared.host_settings`` declares."""
    return tuple(HOST_SETTINGS_BY_KEY[key] for key in keys)


PAGE = SettingsPage(
    key="sandboxes",
    title="Sandboxes",
    section="Infrastructure",
    groups=(
        SettingGroup(
            "New sandboxes",
            (
                Setting(
                    "active_host",
                    "Start on",
                    document="servers",
                    default="",
                    refers_to="server",
                    description=(
                        "Every new sandbox goes there. Existing sandboxes stay on their server."
                    ),
                ),
                Setting(
                    "default_execution_profile",
                    "Isolation",
                    former_label="New session isolation policy",
                    default="trusted-v1",
                    choices={
                        "trusted-v1": "Container",
                        "untrusted-kata-v1": "Virtual machine (Kata)",
                    },
                    applies_to="New sandboxes",
                    consequence=Consequence(
                        "Sandboxes share the server's kernel.", to="trusted-v1"
                    ),
                    env="AGENT_DEFAULT_EXECUTION_PROFILE",
                    description=(
                        "Isolation for new sessions; existing ones keep theirs. Public untrusted "
                        "work needs untrusted-kata-v1 and a qualified Kata host."
                    ),
                    guide="operations.md#scheduling-and-runtime-attestation",
                ),
            ),
        ),
        SettingGroup(
            "Size",
            _server_settings(
                "sandbox_cpu_millicores",
                "sandbox_memory_mib",
                "sandbox_disk_mib",
                "shared_resident_capacity",
            ),
        ),
        SettingGroup(
            "Limits",
            _server_settings(
                "agent_timeout_s",
                "chat_idle_timeout_s",
                "source_import_max_mib",
                "restore_points_per_sandbox",
            ),
        ),
        SettingGroup(
            "Terminals",
            _server_settings(
                "terminal_idle_ttl_s",
                "terminal_hard_ttl_s",
                "terminal_max_sessions",
                "terminal_max_sessions_per_workspace",
                "terminal_max_streams_per_session",
                "terminal_buffer_max_mib",
                "terminal_buffer_max_events",
                "terminal_output_max_mib",
                "terminal_input_max_kib",
            ),
            advanced=True,
        ),
        SettingGroup(
            "Files and commands",
            _server_settings(
                "workspace_command_timeout_s",
                "workspace_command_output_max_mib",
                "workspace_file_write_max_mib",
                "workspace_file_preview_max_kib",
                "workspace_directory_max_entries",
                "workspace_download_max_mib",
            ),
            advanced=True,
        ),
        SettingGroup(
            "Server safety",
            _server_settings(
                "storage_min_available_mib",
                "lease_ttl_s",
                "kata_guest_network_resync_s",
            ),
            advanced=True,
        ),
    ),
)

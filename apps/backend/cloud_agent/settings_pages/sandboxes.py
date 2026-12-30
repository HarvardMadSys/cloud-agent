"""Settings → Sandboxes: what a new sandbox gets, and the limits every server keeps."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY, Consequence, HostSetting
from cloud_agent_shared.s3_bucket_name import is_s3_bucket_name
from cloud_agent_shared.sandbox_archive_settings import (
    DEFAULT_MAX_ARCHIVE_BYTES,
    DEFAULT_MULTIPART_PART_BYTES,
    DEFAULT_MULTIPART_THRESHOLD_BYTES,
    MAX_ARCHIVE_BYTES,
    MAX_MULTIPART_PART_BYTES,
    MAX_SINGLE_UPLOAD_BYTES,
    MIN_MULTIPART_PART_BYTES,
    SANDBOX_ARCHIVE_BUCKET,
    is_access_key_id,
    is_account_id,
    is_kms_key_arn,
    is_secret_access_key,
)

if TYPE_CHECKING:
    from collections.abc import Callable


def _server_settings(*keys: str) -> tuple[HostSetting, ...]:
    """Settings of every server, which ``cloud_agent_shared.host_settings`` declares."""
    return tuple(HOST_SETTINGS_BY_KEY[key] for key in keys)


def _empty_or(check: Callable[[str], bool]) -> Callable[[str], bool]:
    """``check`` for a text that may be left empty."""
    return lambda value: not value or check(value)


def _trimmed(value: str) -> bool:
    return value == value.strip()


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
                    former_label="New sandbox location",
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
            "Archives",
            (
                Setting(
                    "enabled",
                    "Archive to S3",
                    former_label="Enable sandbox archives",
                    search_words="access key workload identity KMS versioning",
                    document="sandbox-archive",
                    default=False,
                    consequence=Consequence(
                        "Sandboxes deleted from now on leave no copy.", to=False
                    ),
                    description=(
                        "Keeps checkpoints, environment snapshots and the sandboxes of deleted "
                        "tasks in S3. While off, a deleted task's sandbox is removed without a "
                        "copy, and none can move to another server. Servers hold no S3 credential: "
                        "the control plane signs each of their requests."
                    ),
                    guide="operations.md#sandbox-archives",
                ),
            ),
        ),
        SettingGroup(
            "Archives",
            (
                Setting(
                    "checkpoints_enabled",
                    "Restorable checkpoints",
                    former_label="Save restorable checkpoints",
                    search_words="checkpoint restore migration",
                    document="sandbox-archive",
                    default=True,
                    description=(
                        "Each clean stop keeps a copy to restore the sandbox from, on another "
                        "server too. Each stop takes longer."
                    ),
                ),
                Setting(
                    "bucket",
                    "Bucket",
                    former_label="S3 bucket",
                    search_words="s3_uri destination",
                    document="sandbox-archive",
                    default=SANDBOX_ARCHIVE_BUCKET,
                    check=is_s3_bucket_name,
                    hint="Use 3 to 63 lowercase letters, digits, dots or hyphens.",
                    description="Copies go to s3://<bucket>/cloud-agent/sandbox. "
                    "Cannot be changed once one is stored there.",
                ),
                Setting(
                    "region",
                    "Region",
                    former_label="AWS region",
                    document="sandbox-archive",
                    default="",
                    maximum_length=128,
                    check=_trimmed,
                    hint="Remove leading or trailing spaces.",
                ),
                Setting(
                    "aws_access_key_id",
                    "Access key ID",
                    former_label="AWS access key ID",
                    document="sandbox-archive",
                    default="",
                    check=_empty_or(is_access_key_id),
                    hint="Enter a 20-character AWS access key ID.",
                    description=(
                        "Without one, the control plane uses its own workload identity, which needs "
                        "the bucket owner and the KMS key."
                    ),
                ),
                Setting(
                    "aws_secret_access_key",
                    "Secret access key",
                    former_label="AWS secret access key",
                    document="sandbox-archive",
                    default="",
                    secret=True,
                    maximum_length=40,
                    check=_empty_or(is_secret_access_key),
                    hint="Enter a 40-character AWS secret access key.",
                    sent_to=("aws_access_key_id",),
                ),
                Setting(
                    "expected_bucket_owner",
                    "Bucket owner",
                    former_label="Expected bucket owner",
                    document="sandbox-archive",
                    default="",
                    check=_empty_or(is_account_id),
                    hint="Enter a 12-digit AWS account ID.",
                ),
                Setting(
                    "kms_key_arn",
                    "KMS key ARN",
                    former_label="Customer-managed KMS key ARN",
                    document="sandbox-archive",
                    default="",
                    maximum_length=2048,
                    check=_empty_or(is_kms_key_arn),
                    hint="Enter a KMS key ARN ending in key/<key-id>; aliases are not accepted.",
                ),
            ),
            when=({"enabled": True},),
        ),
        SettingGroup(
            "Archive upload",
            (
                Setting(
                    "max_archive_bytes",
                    "Largest archive",
                    former_label="Maximum archive bytes",
                    document="sandbox-archive",
                    default=DEFAULT_MAX_ARCHIVE_BYTES,
                    minimum=1,
                    maximum=MAX_ARCHIVE_BYTES,
                    unit="bytes",
                ),
                Setting(
                    "multipart_threshold_bytes",
                    "Upload in parts from",
                    former_label="Multipart threshold bytes",
                    document="sandbox-archive",
                    default=DEFAULT_MULTIPART_THRESHOLD_BYTES,
                    minimum=1,
                    maximum=MAX_SINGLE_UPLOAD_BYTES,
                    unit="bytes",
                ),
                Setting(
                    "multipart_part_bytes",
                    "Part size",
                    former_label="Multipart part bytes",
                    document="sandbox-archive",
                    default=DEFAULT_MULTIPART_PART_BYTES,
                    minimum=MIN_MULTIPART_PART_BYTES,
                    maximum=MAX_MULTIPART_PART_BYTES,
                    unit="bytes",
                ),
            ),
            advanced=True,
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

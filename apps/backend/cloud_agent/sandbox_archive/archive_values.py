"""The sandbox archive settings, and which of their values do not go together.

:class:`~cloud_agent_shared.sandbox_archive_settings.SandboxArchivePolicy` has the same rules and
says the first that fails. An administrator gets each at the setting that needs a change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.sandbox_archive.sandbox_archive_credentials import open_archive_secret
from cloud_agent.setting_definition import Setting
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicyError,
    archive_bucket,
    kms_key_place,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

ARCHIVE_SETTINGS: dict[str, Setting] = {
    setting.key: setting
    for page in SETTINGS_PAGES
    for group in page.groups
    for setting in group.settings
    if isinstance(setting, Setting) and setting.document == "sandbox-archive"
}


def unfit_archive_values(values: Mapping[str, Any], refused: Collection[str]) -> dict[str, str]:
    """What needs a change so that ``values`` go together, each with its message.

    ``refused`` has a value that is wrong alone. It counts as present and is not refused again.
    """

    def given(key: str) -> bool:
        return bool(values.get(key)) or key in refused

    unfit = {}
    key_id, secret = given("aws_access_key_id"), given("aws_secret_access_key")
    if key_id and not secret:
        unfit["aws_secret_access_key"] = "Enter the AWS secret access key."
    if secret and not key_id:
        unfit["aws_access_key_id"] = "Enter the AWS access key ID."
    if values["enabled"]:
        needed = {"region": "Enter the AWS region."}
        if not (key_id or secret):
            needed["expected_bucket_owner"] = "Enter the expected bucket owner."
            needed["kms_key_arn"] = "Enter the customer-managed KMS key ARN."
        unfit.update({key: message for key, message in needed.items() if not given(key)})
    if values["kms_key_arn"]:
        region, account = kms_key_place(values["kms_key_arn"])
        if values["region"] not in ("", region):
            unfit["kms_key_arn"] = "The KMS key region must match the archive region."
        elif values["expected_bucket_owner"] not in ("", account):
            unfit["kms_key_arn"] = "The KMS key account must match the expected bucket owner."
    if values["multipart_threshold_bytes"] > values["max_archive_bytes"]:
        unfit["multipart_threshold_bytes"] = "Must not be larger than the largest archive."
    return unfit


def stored_bucket(s3_uri: Any) -> Any:
    """The bucket of a stored address, or the address itself where it names none."""
    try:
        return archive_bucket(s3_uri)
    except SandboxArchivePolicyError:
        return s3_uri


def archive_problems(stored: Mapping[str, Any]) -> dict[str, str]:
    """Why stored values cannot be used, by setting. One is enough to stop every archive."""
    problems = {}
    for key, value in stored.items():
        setting = ARCHIVE_SETTINGS[key]
        try:
            if setting.secret:
                open_archive_secret({key: value})
            else:
                setting.validate(value)
        except SandboxArchivePolicyError:
            problems[key] = "The saved key cannot be decrypted. Enter it again."
        except ValueError as exc:
            problems[key] = f"The saved value cannot be used. {exc}"
    usable = {
        **{setting.key: setting.default for setting in ARCHIVE_SETTINGS.values()},
        **{key: value for key, value in stored.items() if key not in problems},
    }
    return {**unfit_archive_values(usable, problems), **problems}

"""What of a save of the configuration can be checked without the database."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from cloud_agent import settings
from cloud_agent.domain.compute_forms import LEASE, stored_pool_value, stored_value
from cloud_agent.domain.configuration import SettingRefusal
from cloud_agent.domain.errors import Unavailable
from cloud_agent.sandbox_archive.sandbox_archive_credentials import seal_archive_storage
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent.settings_pages.lease import LEASE_SETTINGS
from cloud_agent.settings_pages.server import SERVER_SETTINGS
from cloud_agent_shared.host_settings import (
    HOST_SETTINGS_BY_KEY,
    HostSetting,
    validate_admin_change,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from cloud_agent.domain.configuration import DocumentName, Edit
    from cloud_agent.setting_definition import Setting

#: Every setting with a place on the Settings pages, by its document and key.
PLACED: dict[tuple[DocumentName, str], Setting | HostSetting] = {
    (setting.document, setting.key): setting
    for page in SETTINGS_PAGES
    for group in page.groups
    for setting in group.settings
}
#: The settings of the documents that are no Settings page.
_ELSEWHERE: dict[DocumentName, Mapping[str, Setting | HostSetting]] = {
    # One server has values of its own for what every server has.
    "server": {**HOST_SETTINGS_BY_KEY, **SERVER_SETTINGS},
    "lease": LEASE_SETTINGS,
}


def setting_of(document: DocumentName, key: str) -> Setting | HostSetting | None:
    """The setting of that key, or ``None`` when this release has none in the document."""
    if document in _ELSEWHERE:
        return _ELSEWHERE[document].get(key)
    return PLACED.get((document, key))


def checked_edits(edits: Iterable[Edit]) -> tuple[list[Edit], list[SettingRefusal]]:
    """The edits with their values as they are stored, and every value that is refused alone.

    A refused setting is no longer in its edit.

    Raises:
        SettingsEncryptionError: A secret cannot be encrypted.
    """
    checked, refusals = [], []
    for edit in edits:
        values = {}
        for key, value in edit.changes.items():
            try:
                values[key] = _stored(edit.document, key, value)
            except ValueError as exc:
                refusals.append(SettingRefusal(edit.document, edit.target, key, str(exc)))
        checked.append(replace(edit, changes=values))
    return checked, refusals


def _stored(document: DocumentName, key: str, value: Any) -> Any:
    """One checked value as it is stored; ``None`` returns the setting to its default."""
    setting = setting_of(document, key)
    if setting is None:
        raise ValueError(f"There is no setting {key}.")
    if document == "application":
        return settings.encode_change(key, value)
    if isinstance(setting, HostSetting):
        return validate_admin_change({key: value})[key]
    if document == "compute":
        if value is None or stored_value(key, value) is None:
            return None
        return stored_value(key, setting.validate(value))
    if document == "lease":
        return None if value is None else LEASE.stored(key, setting.validate(value))
    if document == "autoscaling":
        return None if value is None else stored_pool_value(key, setting.validate(value))
    # An empty text is the default, which is not stored.
    if value is None or setting.validate(value) == "":
        return None
    if not setting.secret:
        return value
    try:
        return seal_archive_storage({key: value})[key]
    except SandboxArchivePolicyError as exc:
        raise settings.SettingsEncryptionError(str(exc)) from exc


def use_saved_settings(revision: int, encoded: Mapping[str, Any]) -> None:
    """Use what was just saved, or say that it is saved all the same.

    The save has read every secret by then. What still fails here must not look like a save that
    failed.
    """
    try:
        settings.apply_settings(revision, encoded)
    except settings.SettingsEncryptionError:
        raise Unavailable(
            "settings_saved_not_loaded",
            "The changes are saved, but settings secrets cannot be loaded. "
            "Check the server encryption key.",
        ) from None

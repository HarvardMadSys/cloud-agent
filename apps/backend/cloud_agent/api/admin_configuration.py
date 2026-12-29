"""What administrators can configure, and the one save of it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, Request

from cloud_agent import settings
from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.admin_settings import managed_settings, refuse_unreachable_webhook
from cloud_agent.api.deps import get_client_ip, get_required_storage, verify_admin_access
from cloud_agent.application.configuration import checked_edits, use_saved_settings
from cloud_agent.domain.configuration import SettingRefusal
from cloud_agent.domain.errors import Unavailable
from cloud_agent.schemas.configuration import (
    ConfigurationChangedAnswer,
    ConfigurationResponse,
    SaveConfigurationRequest,
    SaveConfigurationResponse,
    SavedDocumentView,
    SettingsRefusedAnswer,
    settings_pages,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.configuration import Edit
    from cloud_agent.storage.assembly import Storage


router = admin_router("/admin/agent/configuration")


@router.get("", response_model=ConfigurationResponse, response_model_exclude_none=True)
async def read_configuration() -> ConfigurationResponse:
    """Return the Settings pages with their groups and settings, without any saved value."""
    return ConfigurationResponse(pages=settings_pages())


async def _refused_by_the_deployment(
    edits: Sequence[Edit], refused: Sequence[SettingRefusal]
) -> list[SettingRefusal]:
    """What the site files and the network refuse beside what is ``refused`` already."""
    alone = {(refusal.document, refusal.key) for refusal in refused}
    changes = {
        key: value
        for edit in edits
        for key, value in edit.changes.items()
        if edit.document == "application" and (edit.document, key) not in alone
    }
    refusals = [
        SettingRefusal(
            "application", None, key, "Set by this deployment's site files. Change it there."
        )
        for key in changes
        if key in managed_settings()
    ]
    try:
        await refuse_unreachable_webhook(changes)
    except settings.InvalidSetting as exc:
        refusals.append(SettingRefusal("application", None, exc.key, str(exc)))
    return refusals


@router.put(
    "",
    response_model=SaveConfigurationResponse,
    response_model_exclude_none=True,
    responses={
        409: {
            "model": ConfigurationChangedAnswer,
            "description": "Somebody else changed a setting of the save since it was reviewed.",
        },
        422: {
            "model": SettingsRefusedAnswer,
            "description": "Settings that cannot be saved. For a request that is not a save, "
            "detail is a list of what is wrong with it.",
        },
        503: {
            "description": "The settings, or the server encryption key, cannot be used now. The "
            "type settings_saved_not_loaded says that the changes were saved all the same.",
        },
    },
)
async def save_configuration(
    body: SaveConfigurationRequest,
    request: Request,
    store: Storage = Depends(get_required_storage),
    admin_id: str = Depends(verify_admin_access),
) -> SaveConfigurationResponse:
    """Save changes to several documents together, and record them, or save nothing.

    Two administrators who changed different settings both succeed.
    """
    requested = [changes.edit() for changes in body.documents]
    try:
        edits, refused = checked_edits(requested)
        refused += await _refused_by_the_deployment(requested, refused)
        saved = await store.configuration.save(
            edits,
            refused=refused,
            actor_id=admin_id,
            admin_ip=get_client_ip(request),
            note=(body.note or "").strip() or None,
        )
    except (settings.SettingsEncryptionError, SandboxArchivePolicyError):
        raise Unavailable(
            "unavailable",
            "Settings secrets cannot be read or stored. Check the server encryption key.",
        ) from None
    for document in saved:
        if document.document == "application":
            use_saved_settings(document.revision, document.values)
    return SaveConfigurationResponse(
        documents=[
            SavedDocumentView(document=one.document, host=one.host, revision=one.revision)
            for one in saved
        ]
    )

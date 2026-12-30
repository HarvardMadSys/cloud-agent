"""What administrators can configure, and the one save of it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from fastapi import Depends, HTTPException, Query, Request

from cloud_agent import settings
from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.admin_compute import get_compute_commands
from cloud_agent.api.admin_settings import refuse_unreachable_webhook, terms_from_site_files
from cloud_agent.api.deps import get_client_ip, get_required_storage, verify_admin_access
from cloud_agent.application.compute.autoscaling_save import save_with_pool
from cloud_agent.application.configuration import checked_edits, setting_of, use_saved_settings
from cloud_agent.application.configuration_view import (
    document_states,
    recorded_changes,
    recorded_settings,
    setting_history,
    setup_state,
    value_now,
)
from cloud_agent.domain.audit import PEOPLE
from cloud_agent.domain.configuration import (
    WHAT_NAMES_ONE,
    DocumentName,
    SettingRefusal,
    names,
    names_one,
)
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.schemas.configuration import (
    ConfigurationChangedAnswer,
    ConfigurationHistoryResponse,
    ConfigurationResponse,
    SaveConfigurationRequest,
    SaveConfigurationResponse,
    SavedDocumentView,
    SettingsRefusedAnswer,
    SettingState,
    lease_groups,
    server_groups,
    settings_pages,
)
from cloud_agent.schemas.hosts import HOST_NAME_PATTERN
from cloud_agent_shared.storable_fields import NO_NUL_PATTERN, DbBigint

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.application.compute.compute_resources import ComputeCommands
    from cloud_agent.domain.configuration import Edit
    from cloud_agent.storage.assembly import Storage


router = admin_router("/admin/agent/configuration")

_SITE_FILES = "Set by this deployment's site files. Change it there."


@router.get("", response_model=ConfigurationResponse, response_model_exclude_none=True)
async def read_configuration(
    store: Storage = Depends(get_required_storage),
) -> ConfigurationResponse:
    """Return the Settings pages, with what each setting is now and which servers use it.

    A secret says only whether it is set. A stored value that cannot be used says why. The values of
    one server are in the answer of its pool, and those of its lease in that of the compute servers.
    """
    documents, servers = await store.configuration.read()
    states = document_states(documents, servers)
    for key, value in terms_from_site_files().items():
        states["application"].settings[key] = SettingState(value=value, read_only=_SITE_FILES)
    return ConfigurationResponse(
        pages=settings_pages(states),
        server=server_groups(),
        lease=lease_groups(),
        documents=states,
        setup=setup_state(documents),
    )


@router.get(
    "/history", response_model=ConfigurationHistoryResponse, response_model_exclude_none=False
)
async def read_history(
    store: Storage = Depends(get_required_storage),
    document: DocumentName | None = Query(None, description="Of every document without it."),
    host: str | None = Query(
        None,
        max_length=253,
        pattern=HOST_NAME_PATTERN,
        description="The server, with the document server.",
    ),
    allocation_id: str | None = Query(
        None,
        min_length=1,
        max_length=128,
        pattern=NO_NUL_PATTERN,
        description="The allocation, with the document lease. What was saved of its server on an "
        "earlier node is in its history too.",
    ),
    key: str | None = Query(
        None,
        min_length=1,
        max_length=128,
        pattern=NO_NUL_PATTERN,
        description="One setting of the document.",
    ),
    actors: Literal["people", "all"] = Query(
        "people",
        description="Whose changes, as in the audit log: people leaves out what the control plane "
        "did by itself, such as auto-scaling. The history of one setting always has all.",
    ),
    before: DbBigint | None = Query(None, ge=1, description="The next_before of an answer."),
    limit: int = Query(
        50, ge=1, le=100, description="Of saves. Each has every setting that it changed."
    ),
) -> ConfigurationHistoryResponse:
    """Return who changed the configuration, newest first, from the audit trail.

    With key it is the history of one setting: the value in use is marked, and one that no record
    explains has nobody who saved it. Empty means that nobody changed the default. To go back to a
    value, save it. A secret is not recorded and cannot come back.
    """
    if not names_one(document, host=host, allocation_id=allocation_id):
        raise HTTPException(422, WHAT_NAMES_ONE)
    if key is not None and document is None:
        raise HTTPException(422, "Name the document of a key.")
    place = None if document is None else (document, host or allocation_id)
    if place is not None and key is not None and setting_of(place[0], key) is None:
        raise Refused("not_found", "setting_not_found", f"There is no setting {key}.")
    current, found = await store.configuration.history(
        place=place,
        key=key,
        actor_types=PEOPLE if actors == "people" and key is None else (),
        before_id=before,
        limit=limit + 1,
    )
    if place is not None and current is None:
        if document == "lease":
            raise Refused("not_found", "allocation_not_found", "The allocation does not exist.")
        raise Refused("not_found", "server_not_found", f"There is no server {host}.")
    saves, more = found[:limit], len(found) > limit
    if place is None or key is None or current is None:
        changes = recorded_changes(saves)
    else:
        now = value_now(current, key)
        if place[0] == "application":
            now = terms_from_site_files().get(key, now)
        changes = setting_history(place, key, now, saves, newest=before is None, oldest=not more)
    return ConfigurationHistoryResponse(changes=changes, next_before=saves[-1].id if more else None)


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
        SettingRefusal("application", None, key, _SITE_FILES)
        for key in changes
        if key in terms_from_site_files()
    ]
    try:
        await refuse_unreachable_webhook(changes)
    except settings.InvalidSetting as exc:
        refusals.append(SettingRefusal("application", None, exc.key, str(exc)))
    return refusals


@router.put(
    "",
    response_model=SaveConfigurationResponse,
    response_model_exclude_none=False,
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
    commands: ComputeCommands = Depends(get_compute_commands),
    admin_id: str = Depends(verify_admin_access),
) -> SaveConfigurationResponse:
    """Save changes to several documents together, and record them, or save nothing.

    Two administrators who changed different settings both succeed.
    """
    requested = [changes.edit() for changes in body.documents]
    try:
        edits, refused = checked_edits(requested)
        refused += await _refused_by_the_deployment(requested, refused)
        saved = await save_with_pool(
            store,
            commands,
            edits,
            refused,
            actor_id=admin_id,
            admin_ip=get_client_ip(request),
            note=(body.note or "").strip() or None,
        )
    except settings.SettingsEncryptionError:
        raise Unavailable(
            "unavailable",
            "Settings secrets cannot be read or stored. Check the server encryption key.",
        ) from None
    for document in saved:
        if document.document == "application":
            use_saved_settings(document.revision, document.values)
    return SaveConfigurationResponse(
        documents=[
            SavedDocumentView(
                document=one.document,
                **names(one.document, one.target),
                revision=one.revision,
                changes=recorded_settings(one.document, one.changes),
            )
            for one in saved
        ]
    )

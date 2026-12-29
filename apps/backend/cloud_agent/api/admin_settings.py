"""Administrator access to persisted deployment settings."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent import settings
from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    require_store,
    verify_admin_access,
)
from cloud_agent.deployment import site_content
from cloud_agent.deployment.operational_health import WebhookRefused, guard_webhook
from cloud_agent_shared.storable_fields import DbBigint

if TYPE_CHECKING:
    from cloud_agent.ports import AuditRepository, SettingsRepository


class _SettingsStorage(Protocol):
    """The settings capability and the audit trail for accepted changes."""

    settings: SettingsRepository
    audit: AuditRepository


class UpdateSettingsRequest(BaseModel):
    """A partial settings update; omitted keys keep their values.

    With ``expected_revision``, it applies only if nothing was saved since.
    """

    model_config = ConfigDict(extra="forbid")

    settings: dict[str, Any]
    expected_revision: DbBigint | None = Field(None, ge=0)


def _settings_view(revision: int, encoded: Any) -> dict[str, Any]:
    """The editor response, with settings the deployment's site files replace shown read-only."""
    view = settings.settings_response(revision, encoded)
    terms = site_content.site_content().terms
    if terms:
        for definition in view["definitions"]:
            if definition["key"] in site_content.TERMS_SETTINGS:
                definition["read_only"] = True
                definition["description"] = (
                    "Set by this deployment's site files (terms.<locale>.txt), which replace "
                    "this setting. Change the Terms there."
                )
        view["values"]["accounts.terms_url"] = ""
        view["values"]["accounts.terms_text"] = site_content.terms_text_for(terms)
    return view


#: A longer text is audited by this many of its first characters, its length and a hash.
_AUDITED_CHARS = 4096


def _refuse_managed(changes: dict[str, Any]) -> None:
    """Refuse an edit the deployment's Terms files would silently override."""
    if site_content.site_content().terms and set(changes) & set(site_content.TERMS_SETTINGS):
        raise HTTPException(
            status_code=409,
            detail="The Terms of Service are set by this deployment's site files. Change them there.",
        )


async def _refuse_unreachable_webhook(changes: dict[str, Any]) -> None:
    """Refuse an alert webhook whose host does not resolve to public addresses only."""
    setting = settings.SETTINGS_BY_KEY[settings.ALERT_WEBHOOK_SETTING]
    url = changes.get(setting.key)
    if not isinstance(url, str) or not url.strip():
        return
    try:
        await guard_webhook(url.strip())
    except WebhookRefused as exc:
        raise settings.InvalidSetting(
            setting.key, f"Invalid value for {setting.label} ({setting.key}). {exc}"
        ) from None


def _audited(value: Any) -> Any:
    """``value`` as the audit entry records it: a long text shortened.

    The hash tells apart two texts that differ only in what is left out.
    """
    if not isinstance(value, str) or len(value) <= _AUDITED_CHARS:
        return value
    digest = hashlib.sha256(value.encode()).hexdigest()[:16]
    return f"{value[:_AUDITED_CHARS]}… ({len(value):,} characters, SHA-256 {digest})"


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent/settings",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


@router.get("")
async def read_settings(
    store: _SettingsStorage | None = Depends(get_storage),
) -> dict[str, Any]:
    """Return editable setting definitions and values without exposing secrets."""
    revision, encoded = await require_store(store).settings.read_settings()
    try:
        return _settings_view(revision, encoded)
    except (settings.SettingsEncryptionError, ValueError):
        raise HTTPException(
            status_code=503,
            detail="Settings cannot be loaded. Check persisted configuration and the server encryption key.",
        ) from None


@router.put("")
async def update_settings(
    payload: UpdateSettingsRequest,
    request: Request,
    store: _SettingsStorage | None = Depends(get_storage),
    admin_id: str = Depends(verify_admin_access),
) -> dict[str, Any]:
    """Validate and atomically persist the submitted settings, recording safe changes."""
    storage = require_store(store)
    _refuse_managed(payload.settings)
    try:
        changes = settings.encode_changes(payload.settings)
        await _refuse_unreachable_webhook(payload.settings)
        revision, encoded, previous = await storage.settings.update_settings(
            changes, expected_revision=payload.expected_revision
        )
    except settings.SettingsRevisionConflict:
        raise HTTPException(
            status_code=409,
            detail=(
                "Settings changed after this review. Refresh the settings, check the "
                "current values, and review the changes again."
            ),
        ) from None
    except settings.InvalidSetting as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": {"type": "invalid_setting", "setting": exc.key, "message": str(exc)}},
        ) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except settings.SettingsEncryptionError:
        raise HTTPException(
            status_code=503,
            detail="Settings secrets cannot be stored. Check the server encryption key.",
        ) from None

    try:
        settings.apply_settings(revision, encoded)
    except settings.SettingsEncryptionError:
        raise HTTPException(
            status_code=503,
            detail="Settings secrets cannot be loaded. Check the server encryption key.",
        ) from None
    current_view = _settings_view(revision, encoded)
    defaults = {
        definition["key"]: definition["default"] for definition in current_view["definitions"]
    }
    safe_changes = {}
    for key in changes:
        if key in current_view["secret_configured"]:
            safe_changes[key] = {
                "previous": "[redacted]" if previous.get(key) else None,
                "value": "[redacted]" if current_view["secret_configured"].get(key) else None,
            }
        else:
            safe_changes[key] = {
                "previous": _audited(previous.get(key, defaults.get(key))),
                "value": _audited(current_view["values"].get(key)),
            }
    await log_admin_action(
        storage,
        get_client_ip(request),
        "agent.settings.update",
        details={"revision": revision, "changes": safe_changes},
        actor_id=admin_id,
    )
    return current_view

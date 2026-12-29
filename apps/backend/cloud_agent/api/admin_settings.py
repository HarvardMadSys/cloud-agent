"""Administrator access to persisted deployment settings."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent import settings
from cloud_agent.accounts.tokens import rate_limit_key
from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    require_store,
    verify_admin_access,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.deployment import site_content
from cloud_agent.deployment.operational_health import (
    WebhookRefused,
    guard_webhook,
    send_test_alert,
)
from cloud_agent_shared.storable_fields import DbBigint

if TYPE_CHECKING:
    from cloud_agent.ports import AuditRepository, LocalAccountRepository, SettingsRepository

#: Test alerts allowed in each window, in seconds; a window starts at a multiple of its length.
#: They count for the whole deployment, whoever sends them and whatever address is saved, so that
#: none can be flooded.
_TEST_ALERT_LIMITS = ((600, 5), (86400, 30))


class _SettingsStorage(Protocol):
    """The settings capability, which records each accepted change."""

    settings: SettingsRepository


class _AlertTestStorage(_SettingsStorage, Protocol):
    """What a test alert needs beside the settings: the audit trail, and the counted attempts."""

    audit: AuditRepository
    local_accounts: LocalAccountRepository


class AlertTestResult(BaseModel):
    """What came back for a test alert."""

    delivered: bool
    status: int | None = Field(
        description="The HTTP status the receiver answered with; null when it did not answer."
    )
    message: str = Field(description="The same in words.")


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


router = admin_router("/admin/agent/settings")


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
    """Validate the submitted settings, then persist and record them in one transaction."""
    storage = require_store(store)
    _refuse_managed(payload.settings)
    try:
        changes = settings.encode_changes(payload.settings)
        await _refuse_unreachable_webhook(payload.settings)
        revision, encoded = await storage.settings.update_settings(
            changes,
            expected_revision=payload.expected_revision,
            actor_id=admin_id,
            admin_ip=get_client_ip(request),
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
    return _settings_view(revision, encoded)


@router.post(
    "/test-alert",
    responses={
        409: {"description": "No alert webhook URL is saved."},
        429: {"description": "Too many test alerts were sent in this ten-minute period or day."},
    },
)
async def post_test_alert(
    request: Request,
    store: _AlertTestStorage | None = Depends(get_storage),
    admin_id: str = Depends(verify_admin_access),
) -> AlertTestResult:
    """Post one test message to the saved alert webhook and say what came back."""
    storage = require_store(store)
    # The address as saved: this process may not have picked up the last save yet.
    revision, encoded = await storage.settings.read_settings()
    try:
        settings.apply_settings(revision, encoded)
    except settings.SettingsEncryptionError:
        raise HTTPException(
            status_code=503,
            detail="Settings secrets cannot be loaded. Check the server encryption key.",
        ) from None
    if not settings.text_setting(settings.ALERT_WEBHOOK_SETTING).strip():
        raise typed_error(409, "alert_webhook_missing", "Save an alert webhook URL first.")
    await _count_test_alert(storage.local_accounts)
    answer = await send_test_alert()
    await log_admin_action(
        storage,
        get_client_ip(request),
        "agent.settings.test_alert",
        {"status": answer.status, "message": answer.message},
        success=answer.delivered,
        actor_id=admin_id,
    )
    return AlertTestResult(delivered=answer.delivered, status=answer.status, message=answer.message)


async def _count_test_alert(accounts: LocalAccountRepository) -> None:
    """Count one test alert, or refuse it over a limit; a refused one does not count for the day."""
    for window_s, limit in _TEST_ALERT_LIMITS:
        bucket = f"test_alert_{window_s}"
        wait = await accounts.hit_rate_limit(
            bucket=bucket,
            key_hash=rate_limit_key(bucket, "deployment"),
            window_s=window_s,
            limit=limit,
        )
        if wait > 0:
            raise typed_error(
                429,
                "rate_limited",
                "Too many test alerts were sent: at most 5 in each ten-minute period and 30 in "
                "each day (UTC). Try again later.",
                **{"Retry-After": str(math.ceil(wait))},
            )

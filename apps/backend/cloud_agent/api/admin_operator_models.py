"""Admin routes for the models this deployment provides.

A provided connection is the deployment's own endpoint and key, offered to every admitted owner;
its models and prices are what the provider lists for that key. The key is write-only, leaves
the control plane in no claim, response, log or audit row, and goes only to the Base URL it was
saved with. A new Base URL, disabling and deleting close every member process still running on
the old state; a new key does not, as no process holds it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import Depends, Query, Request, Response
from pydantic import Field

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    require_store,
    verify_admin_access,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.api.model_connections import (
    _VERIFY_RESPONSES,
    ModelStatusView,
    _ConnectionRoute,
    _Fields,
)
from cloud_agent.application.model_connection_status import connection_statuses
from cloud_agent.application.model_connections import model_connections_enabled
from cloud_agent.application.operator_model_connections import OperatorModelConnections, SavedEdit
from cloud_agent.domain.operator_models import model_notes
from cloud_agent.schemas.config import ProvidedModelNote
from cloud_agent.schemas.operator_models import (
    OperatorModelConnectionList,
    OperatorModelConnectionView,
    OperatorModelNotesUpdate,
    OperatorModelPrices,
    OperatorModelUsageResponse,
    OperatorModelUsageRow,
)
from cloud_agent_shared.model_connections import MAX_API_KEY_CHARS

if TYPE_CHECKING:
    from cloud_agent.domain.operator_models import ModelPrices
    from cloud_agent.ports import (
        AuditRepository,
        HostPoolRepository,
        LocalAccountRepository,
        OperatorModelRepository,
        ResidencyRepository,
    )

_MAX_USAGE_ROWS = 2000
_MAX_USAGE_DAYS = 92


class _Storage(Protocol):
    audit: AuditRepository
    host_pool: HostPoolRepository
    local_accounts: LocalAccountRepository
    operator_models: OperatorModelRepository
    residency: ResidencyRepository


router = admin_router(
    "/admin/agent/operator-model-connections",
    tags=["operator-model-connections"],
    route_class=_ConnectionRoute,
)


class OperatorModelConnectionCreate(_Fields):
    """A new provided connection: its models are what the provider lists for the key."""

    name: str = Field(..., max_length=200)
    base_url: str = Field(..., max_length=1024)
    api_key: str = Field(..., max_length=MAX_API_KEY_CHARS + 64, repr=False)


class OperatorModelConnectionUpdate(_Fields):
    """Change some fields; an omitted field keeps its value. ``api_key`` rotates the key."""

    name: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=1024)
    api_key: str | None = Field(None, max_length=MAX_API_KEY_CHARS + 64, repr=False)
    enabled: bool | None = None


def _view(row: dict[str, Any], prices: dict[str, ModelPrices]) -> OperatorModelConnectionView:
    return OperatorModelConnectionView(
        id=row["id"],
        name=row["name"],
        base_url=row["base_url"],
        models=list(row["models"]),
        enabled=bool(row["enabled"]),
        prices={
            model: OperatorModelPrices(
                input_price=price.input,
                output_price=price.output,
                cache_read_price=price.cache_read,
                cache_write_price=price.cache_write,
            )
            for model, price in prices.items()
            if model in row["models"]
        },
        model_status=[
            ModelStatusView(**status).model_dump() for status in connection_statuses(row)
        ],
        model_notes={
            model: ProvidedModelNote(**note)
            for model, note in model_notes(row.get("model_notes"), list(row["models"])).items()
        },
        key_refused_at=row.get("key_refused_at"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def _answer(store: _Storage, row: dict[str, Any]) -> OperatorModelConnectionView:
    prices = await store.operator_models.operator_prices(connection_ids=[row["id"]])
    return _view(row, prices[row["id"]])


async def _audit(
    request: Request,
    store: _Storage,
    actor: str,
    action: str,
    row: dict[str, Any],
    details: dict[str, Any] | None = None,
) -> None:
    await log_admin_action(
        store,
        get_client_ip(request),
        action,
        {"connection_id": row["id"], "name": row["name"], **(details or {})},
        actor_id=actor,
    )


@router.get("", response_model=OperatorModelConnectionList)
async def list_connections(
    store: _Storage | None = Depends(get_storage),
) -> OperatorModelConnectionList:
    """Every provided connection, with its models, their prices and their verification."""
    store = require_store(store)
    rows = await store.operator_models.list_operator_connections()
    prices = await store.operator_models.operator_prices(connection_ids=[row["id"] for row in rows])
    return OperatorModelConnectionList(
        connections=[_view(row, prices[row["id"]]) for row in rows],
        relay_hosts=await store.operator_models.model_relay_host_count(),
        feature_enabled=model_connections_enabled(),
    )


@router.post(
    "",
    response_model=OperatorModelConnectionView,
    status_code=201,
    responses=_VERIFY_RESPONSES,
)
async def create_connection(
    request: Request,
    body: OperatorModelConnectionCreate,
    actor: str = Depends(verify_admin_access),
    store: _Storage | None = Depends(get_storage),
) -> OperatorModelConnectionView:
    """Read what the key lists, verify it, then add the connection, disabled."""
    OperatorModelConnections.require_enabled()
    store = require_store(store)
    row = await OperatorModelConnections(store).create(**body.model_dump())
    await _audit(
        request,
        store,
        actor,
        "agent.operator_model_connection.create",
        row,
        {"base_url": row["base_url"], "models": row["models"]},
    )
    return await _answer(store, row)


@router.patch(
    "/{connection_id}", response_model=OperatorModelConnectionView, responses=_VERIFY_RESPONSES
)
async def update_connection(
    request: Request,
    connection_id: str,
    body: OperatorModelConnectionUpdate,
    actor: str = Depends(verify_admin_access),
    store: _Storage | None = Depends(get_storage),
) -> OperatorModelConnectionView:
    """Rename, rotate the key of, move, enable or disable a provided connection.

    A new key or Base URL verifies every model it lists before anything is saved. A new Base URL
    needs the key sent alongside it, the stored one included.
    """
    store = require_store(store)
    saved = await OperatorModelConnections(store).edit(
        connection_id,
        requested=body.model_dump(exclude_unset=True, exclude={"api_key"}),
        api_key=body.api_key,
    )
    await _audit_update(request, store, actor, saved)
    return await _answer(store, saved.row)


@router.post(
    "/{connection_id}/refresh-models",
    response_model=OperatorModelConnectionView,
    responses=_VERIFY_RESPONSES,
)
async def refresh_models(
    request: Request,
    connection_id: str,
    actor: str = Depends(verify_admin_access),
    store: _Storage | None = Depends(get_storage),
) -> OperatorModelConnectionView:
    """Read the provider's listing again with the stored key, and follow it.

    Models whose last check could not finish are checked again.
    """
    OperatorModelConnections.require_enabled()
    store = require_store(store)
    saved = await OperatorModelConnections(store).refresh_models(connection_id)
    await _audit_update(request, store, actor, saved)
    return await _answer(store, saved.row)


@router.put("/{connection_id}/model-notes", response_model=OperatorModelConnectionView)
async def set_model_notes(
    request: Request,
    connection_id: str,
    body: OperatorModelNotesUpdate,
    actor: str = Depends(verify_admin_access),
    store: _Storage | None = Depends(get_storage),
) -> OperatorModelConnectionView:
    """Say what each model is for, and recommend some; replaces every note at once."""
    store = require_store(store)
    row, changed = await OperatorModelConnections(store).set_notes(
        connection_id, {model: note.model_dump() for model, note in body.notes.items()}
    )
    if not changed:
        return await _answer(store, row)
    await _audit(
        request,
        store,
        actor,
        "agent.operator_model_connection.update",
        row,
        {"changed": ["model_notes"]},
    )
    return await _answer(store, row)


async def _audit_update(
    request: Request,
    store: _Storage,
    actor: str,
    saved: SavedEdit,
) -> None:
    """One row per kind of change: the key, enabling or disabling, and everything else."""
    row = saved.row
    if saved.key_rotated:
        await _audit(
            request,
            store,
            actor,
            "agent.operator_model_connection.rotate_key",
            row,
            {"api_key": "[redacted]"},
        )
    if "enabled" in saved.changes:
        await _audit(
            request,
            store,
            actor,
            "agent.operator_model_connection.enable"
            if saved.changes["enabled"]
            else "agent.operator_model_connection.disable",
            row,
        )
    changed = sorted(set(saved.changes) - {"enabled"})
    if changed:
        await _audit(
            request,
            store,
            actor,
            "agent.operator_model_connection.update",
            row,
            {"changed": changed},
        )


@router.delete("/{connection_id}", status_code=204)
async def delete_connection(
    request: Request,
    connection_id: str,
    actor: str = Depends(verify_admin_access),
    store: _Storage | None = Depends(get_storage),
) -> Response:
    """Delete a provided connection: its key is erased and its running processes are closed."""
    store = require_store(store)
    row = await OperatorModelConnections(store).delete(connection_id)
    await _audit(request, store, actor, "agent.operator_model_connection.delete", row)
    return Response(status_code=204)


async def _emails(store: _Storage, account_ids: list[str]) -> dict[str, str]:
    """Each account's email where it has one; an unreadable directory answers none."""
    if not account_ids:
        return {}
    try:
        return await store.local_accounts.account_emails(sorted(set(account_ids)))
    except Exception:
        return {}


@router.get("/{connection_id}/usage", response_model=OperatorModelUsageResponse)
async def usage(
    connection_id: str,
    start: date | None = Query(None, alias="from"),
    end: date | None = Query(None, alias="to"),
    store: _Storage | None = Depends(get_storage),
) -> OperatorModelUsageResponse:
    """What each account used of each model per UTC day, at the listed prices of the time."""
    store = require_store(store)
    await OperatorModelConnections(store).live(connection_id)
    today = datetime.now(UTC).date()
    last = end or today
    refused = typed_error(
        422, "invalid_usage_range", f"Choose a range of at most {_MAX_USAGE_DAYS} days."
    )
    try:
        first = start or last - timedelta(days=6)
    except OverflowError:  # No default week before the year 1.
        raise refused from None
    if first > last or (last - first).days >= _MAX_USAGE_DAYS:
        raise refused
    rows = await store.operator_models.operator_usage(
        connection_id=connection_id, start=first, end=last, limit=_MAX_USAGE_ROWS + 1
    )
    page = rows[:_MAX_USAGE_ROWS]
    emails = await _emails(store, [str(row["user_id"]) for row in page])
    return OperatorModelUsageResponse(
        rows=[
            OperatorModelUsageRow(
                day=row["day"],
                account_id=str(row["user_id"]),
                email=emails.get(str(row["user_id"]), ""),
                model=str(row["model"]),
                requests=int(row["requests"]),
                cost_microusd=int(row["cost_microusd"]),
                input_tokens=int(row["input_tokens"]),
                cache_read_tokens=int(row["cache_read_tokens"]),
                cache_write_tokens=int(row["cache_write_tokens"]),
                output_tokens=int(row["output_tokens"]),
                estimated_requests=int(row["estimated_requests"]),
            )
            for row in page
        ],
        truncated=len(rows) > _MAX_USAGE_ROWS,
    )

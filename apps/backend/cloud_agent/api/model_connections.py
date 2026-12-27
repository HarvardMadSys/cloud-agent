"""Owner routes for their own model connections.

Verification happens before anything is saved, inside the same request, so there is no
unverified connection. The key is write-only: encrypted before it is stored, answered by no
route, never echoed by a validation failure, and sent to no Base URL but the one it was saved
with. Each check of a model, or listing, reserves one of the owner's hourly checks atomically
across replicas before any provider call. A change of key or Base URL, disabling and deleting
close every member process still running on the old state.
"""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING, Any, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._progress_answer import answer_with_progress
from cloud_agent.api._sensitive_routes import SensitiveRoute, encodable_422
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import error_detail, typed_error
from cloud_agent.application.kept_models import kept_model_offers
from cloud_agent.application.model_connection_check import (
    CHECK_MESSAGES,
    CHECKS_PER_HOUR,
    CheckStop,
    discover_models,
)
from cloud_agent.application.model_connection_efforts import read_effort_facts, refreshed_efforts
from cloud_agent.application.model_connection_save import (
    CheckLimitReached,
    EditPlan,
    VerificationRefused,
    VerificationTimedOut,
    edited_checks,
    kept_checks,
    plan_edit,
    recheck_model,
    verify_for_save,
)
from cloud_agent.application.model_connection_status import connection_statuses
from cloud_agent.application.model_connections import (
    invalidate_connection,
    model_connection_cipher,
    model_connections_enabled,
    new_connection_id,
)
from cloud_agent.application.model_sign_in import sign_in_offer
from cloud_agent.application.model_sign_in_secret import keeps_key_from_sandbox
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.model_connections import (
    ModelConnectionAccessEnded,
    ModelConnectionConflict,
    ModelConnectionInvalid,
    ModelConnectionModelTaken,
    clean_base_url,
    clean_models,
    clean_name,
    is_connection_id,
    taken_model,
)
from cloud_agent.schemas.config import ModelEffortOffer, ModelSignInOffer
from cloud_agent_shared.model_connections import (
    MAX_API_KEY_CHARS,
    MAX_MODELS,
    valid_api_key,
)

if TYPE_CHECKING:
    from cloud_agent.application.model_connection_check import ReportProgress
    from cloud_agent.application.model_connection_efforts import EffortRead
    from cloud_agent.ports import HostPoolRepository, ModelConnectionRepository, ResidencyRepository


class _ConnectionRoute(SensitiveRoute):
    """Answer which field was invalid and why, never the value that was sent."""

    def domain_response(self, exc: Exception) -> JSONResponse | None:
        if not isinstance(exc, ModelConnectionAccessEnded):
            return None
        return JSONResponse(
            status_code=403,
            content={
                "detail": error_detail(
                    "model_connection_access_ended",
                    "Agent access ended while the connection was being saved. Nothing was saved.",
                )
            },
        )

    def validation_response(self, exc: Exception) -> JSONResponse:
        errors = exc.errors() if isinstance(exc, RequestValidationError) else []
        fields = [
            {
                "field": ".".join(str(part) for part in error.get("loc", ())[1:]),
                "message": str(error.get("msg", "Invalid value."))[:200],
            }
            for error in errors[:10]
        ]
        return encodable_422(
            error_detail(
                "invalid_model_connection",
                (fields[0]["message"] if fields else "Check the connection fields."),
                fields=fields,
            ),
        )


router = APIRouter(
    prefix="/v1/agent/model-connections", tags=["model-connections"], route_class=_ConnectionRoute
)


class _Storage(Protocol):
    model_connections: ModelConnectionRepository
    residency: ResidencyRepository
    host_pool: HostPoolRepository


def _clean(cleaner: Any, value: Any) -> Any:
    if value is None:
        return None
    try:
        return cleaner(value)
    except ModelConnectionInvalid as exc:
        raise ValueError(str(exc)) from None


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("name", check_fields=False)
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return _clean(clean_name, value)

    @field_validator("base_url", check_fields=False)
    @classmethod
    def _base_url(cls, value: str | None) -> str | None:
        return _clean(clean_base_url, value)

    @field_validator("models", check_fields=False)
    @classmethod
    def _models(cls, value: list[str] | None) -> list[str] | None:
        return _clean(clean_models, value)

    @field_validator("api_key", check_fields=False)
    @classmethod
    def _api_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        key = value.strip()
        if not valid_api_key(key):
            raise ValueError(
                f"An API key is 1 to {MAX_API_KEY_CHARS} printable characters, without spaces."
            )
        return key


class ModelConnectionCreate(_Fields):
    """A new connection, saved only once every model has been verified usable."""

    name: str = Field(..., max_length=200)
    base_url: str = Field(..., max_length=1024)
    api_key: str = Field(..., max_length=MAX_API_KEY_CHARS + 64, repr=False)
    models: list[str] = Field(..., max_length=MAX_MODELS * 4)


class ModelConnectionUpdate(_Fields):
    """Change some fields; an omitted one keeps its value. A new Base URL needs ``api_key``."""

    name: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=1024)
    api_key: str | None = Field(None, max_length=MAX_API_KEY_CHARS + 64, repr=False)
    models: list[str] | None = Field(None, max_length=MAX_MODELS * 4)
    enabled: bool | None = None


class ProtocolResultView(BaseModel):
    """What one native API's check found for a model: a diagnostic."""

    status: str
    category: str
    message: str
    http_status: int | None = None


class EffortFactView(BaseModel):
    """What the provider's listings declared about one API's reasoning levels for a model.

    ``reason`` says why it is ``unknown``: ``not_read``, ``listing_unavailable``, ``not_listed``
    or ``not_declared``.
    """

    status: Literal["supported", "unsupported", "unknown"]
    levels: list[str] = Field(default_factory=list)
    source: str = ""
    reason: str = ""


class AgentPathView(BaseModel):
    """How one agent reaches a model: directly, or through the member's helper."""

    runtime: str
    mode: Literal["direct", "translated"]
    client_protocol: str
    upstream_protocol: str


class ModelStatusView(BaseModel):
    """One listed model as its owner sees it.

    ``runtimes`` are the agents a task may run it with now, exactly what the execution gates
    accept.
    """

    model: str
    status: Literal["ready", "unverified", "failed", "unsupported"]
    category: str | None = None
    message: str = ""
    runtimes: list[str]
    paths: list[AgentPathView] = Field(default_factory=list)
    protocols: dict[str, ProtocolResultView] = Field(default_factory=dict)
    #: Each agent a verified model has no path for, with the APIs whose checks it needed.
    unavailable: dict[str, list[str]] = Field(default_factory=dict)
    checked_at: str | None = None
    efforts: dict[str, EffortFactView] = Field(default_factory=dict)
    #: When the listings were last asked; a fact a refresh kept is older.
    efforts_checked_at: str | None = None
    #: Per agent in ``runtimes``, the levels a turn may run at besides Auto.
    agent_efforts: dict[str, ModelEffortOffer] = Field(default_factory=dict)


class VerificationRefusal(BaseModel):
    """Why a save was refused: every verified model's status; nothing was written."""

    type: Literal["model_connection_verification_failed"]
    message: str
    models: list[ModelStatusView]


class VerificationRefusalBody(BaseModel):
    """The 422 a save answers when a model it would list has no usable agent."""

    error: VerificationRefusal


def verification_failed(message: str, refused: VerificationRefused) -> HTTPException:
    """The 422 that lists every model a save checked, and how each one failed."""
    return HTTPException(
        422,
        error_detail(
            "model_connection_verification_failed",
            message,
            models=[ModelStatusView(**status).model_dump() for status in refused.statuses],
        ),
    )


class ModelConnectionView(BaseModel):
    """A connection as its owner sees it: everything but the key."""

    id: str
    name: str
    base_url: str
    models: list[str]
    enabled: bool
    has_api_key: bool
    runtimes: list[str]
    model_status: list[ModelStatusView]
    created_at: str
    updated_at: str
    #: Whether turns on it go through the model relay with the deployment's secret; only then
    #: may ``kept-models`` be offered.
    relayed: bool = False


class RefreshedConnectionView(ModelConnectionView):
    """A connection as a refresh of its reasoning levels left it.

    ``kept_previous_efforts`` is true when a listing read before could not be read this time, so
    what it said then was kept.
    """

    kept_previous_efforts: bool = False


class ModelConnectionList(BaseModel):
    """The owner's connections, and whether this deployment can store keys at all."""

    configured: bool
    #: Off, existing connections can be disabled or deleted, but not added or re-enabled.
    enabled: bool = True
    checks_per_hour: int = CHECKS_PER_HOUR
    max_models: int = MAX_MODELS
    connections: list[ModelConnectionView]
    #: The model provider the owner can create or link an account at for a key; absent when the
    #: deployment offers none or a connection already uses it.
    sign_in: ModelSignInOffer | None = None


class DiscoveredModels(BaseModel):
    """The ids a provider's ``GET /models`` listed; a convenience, not a check."""

    models: list[str]


class KeptModelOfferView(BaseModel):
    """Models the sign-in provider keeps for this deployment that a connection could add."""

    connection_id: str
    connection_name: str
    models: list[str]
    room: int


class KeptModelOffers(BaseModel):
    """What the owner's connections could add; empty when there is nothing to offer."""

    offers: list[KeptModelOfferView]


class AddModelRequest(BaseModel):
    """One model id to add to a connection's list."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(..., max_length=256)

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        return str(_clean(clean_models, [value])[0])


class RecheckModelRequest(AddModelRequest):
    """One listed model id to verify again."""


class DiscoverModelsRequest(_Fields):
    """Where to list model ids, with which key: the form's, before anything is saved.

    Exactly one of ``api_key`` and ``connection_id``, whose stored key is used only for its own
    Base URL.
    """

    base_url: str = Field(..., max_length=1024)
    api_key: str | None = Field(None, max_length=MAX_API_KEY_CHARS + 64, repr=False)
    connection_id: str | None = Field(None, max_length=200)

    @model_validator(mode="after")
    def _one_key(self) -> DiscoverModelsRequest:
        if (self.api_key is None) == (self.connection_id is None):
            raise ValueError("Send either an API key or the saved connection, not both.")
        return self


def _view(row: dict[str, Any]) -> ModelConnectionView:
    statuses = connection_statuses(row)
    return ModelConnectionView(
        id=row["id"],
        name=row["name"],
        base_url=row["base_url"],
        models=list(row["models"]),
        enabled=bool(row["enabled"]),
        has_api_key=row.get("api_key_ciphertext") is not None,
        runtimes=sorted({runtime for status in statuses for runtime in status["runtimes"]}),
        model_status=[ModelStatusView(**status) for status in statuses],
        created_at=row["created_at"].isoformat(),
        updated_at=row["updated_at"].isoformat(),
        relayed=keeps_key_from_sandbox(str(row["base_url"])),
    )


def _cipher() -> Any:
    try:
        return model_connection_cipher()
    except CredentialCipherError:
        raise typed_error(
            503,
            "model_connections_unconfigured",
            "Model connections need the deployment's credential encryption key.",
        ) from None


async def _live(store: _Storage, user_id: str, connection_id: str) -> dict[str, Any]:
    row = (
        await store.model_connections.get_model_connection(
            user_id=user_id, connection_id=connection_id
        )
        if is_connection_id(connection_id)
        else None
    )
    if row is None or row.get("deleted_at") is not None:
        raise typed_error(404, "model_connection_not_found", "Model connection not found.")
    return row


def _require_enabled() -> None:
    if not model_connections_enabled():
        raise typed_error(
            403,
            "model_connections_disabled",
            "This deployment has not turned on model connections.",
        )


def _taken(name: str) -> HTTPException:
    return typed_error(
        409, "model_connection_name_taken", f"You already have a connection named {name}."
    )


async def _model_taken(
    store: _Storage, user_id: str, models: list[str], *, other_than: str = ""
) -> None:
    """Refuse a model another of the owner's connections lists, before spending a check."""
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    taken = taken_model(models, rows, other_than=other_than)
    if taken is None:
        return
    raise _listed_elsewhere(*taken)


def _listed_elsewhere(model: str, name: str) -> HTTPException:
    return HTTPException(
        409,
        error_detail(
            "model_connection_model_taken",
            f"{model} is already on your connection {name}.",
            taken={"model": model, "connection": name},
        ),
    )


@router.get("", response_model=ModelConnectionList)
async def list_connections(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionList:
    """The owner's live connections."""
    rows = await require_store(store).model_connections.list_model_connections(
        user_id=user["user_id"]
    )
    try:
        model_connection_cipher()
        configured = True
    except CredentialCipherError:
        configured = False
    offer = sign_in_offer(rows) if configured else None
    return ModelConnectionList(
        configured=configured,
        enabled=model_connections_enabled(),
        connections=[_view(row) for row in rows],
        sign_in=ModelSignInOffer(
            name=offer.name,
            base_url=offer.base_url,
            creates_account=offer.creates_account,
        )
        if offer
        else None,
    )


_VERIFY_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {
        "model": VerificationRefusalBody,
        "description": "A model has no agent that can use it; nothing was saved.",
    },
    429: {"description": "The owner's hourly checks cannot cover the models to verify."},
    504: {"description": "Verification outlasted the save's bound; nothing was saved."},
}

#: For the saves that stream their progress (``answer_with_progress``).
_SAVE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": (
            "The saved connection. A client that accepts `text/event-stream` is sent, once "
            "verification starts, a `progress` event at each change, "
            '`{"models": [{"model", "state"}]}` with the state `waiting`, `checking` or '
            "`checked`, and then one `answer` event with the `status` and `body` of the answer."
        ),
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
    },
    **_VERIFY_RESPONSES,
}


async def _verified(
    store: _Storage,
    user_id: str,
    *,
    base_url: str,
    api_key: str,
    models: list[str],
    report: ReportProgress | None,
) -> dict[str, dict[str, Any]]:
    """Every model's facts at this endpoint, or the HTTP refusal that saves nothing."""
    try:
        return await verify_for_save(
            store.model_connections,
            user_id=user_id,
            base_url=base_url,
            api_key=api_key,
            models=models,
            report=report,
        )
    except CheckLimitReached:
        raise typed_error(
            429,
            "model_connection_check_limit",
            "Too many verifications in the last hour. Nothing was saved; try again later.",
        ) from None
    except VerificationTimedOut:
        raise typed_error(
            504,
            "model_connection_verification_timeout",
            "Verification took too long. Nothing was saved; check the Base URL and try again.",
        ) from None
    except VerificationRefused as refused:
        raise verification_failed(
            "A model could not be verified for any agent. Nothing was saved.",
            refused,
        ) from None


async def _name_taken(store: _Storage, user_id: str, name: str, *, other_than: str = "") -> bool:
    """Whether another live connection of the owner has ``name``, before spending a check."""
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    return any(row["name"].lower() == name.lower() and row["id"] != other_than for row in rows)


@router.post("", response_model=ModelConnectionView, status_code=201, responses=_SAVE_RESPONSES)
async def create_connection(
    body: ModelConnectionCreate,
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionView | Response:
    """Verify every model, then add the connection; nothing is stored if one fails."""
    _require_enabled()
    live = require_store(store)
    return await answer_with_progress(
        request, lambda report: _created(live, user, body, report), status_code=201
    )


async def _created(
    store: _Storage,
    user: dict[str, Any],
    body: ModelConnectionCreate,
    report: ReportProgress | None,
) -> ModelConnectionView:
    cipher = _cipher()
    if await _name_taken(store, user["user_id"], body.name):
        raise _taken(body.name)
    await _model_taken(store, user["user_id"], body.models)
    checks = await _verified(
        store,
        user["user_id"],
        base_url=body.base_url,
        api_key=body.api_key,
        models=body.models,
        report=report,
    )
    try:
        row = await store.model_connections.create_model_connection(
            user_id=user["user_id"],
            values={
                "id": new_connection_id(),
                "name": body.name,
                "base_url": body.base_url,
                "models": body.models,
                "api_key_ciphertext": cipher.encrypt(body.api_key),
                "model_checks": checks,
            },
        )
    except ModelConnectionConflict:
        raise _taken(body.name) from None
    except ModelConnectionModelTaken as taken:
        raise _listed_elsewhere(taken.model, taken.name) from None
    return _view(row)


@router.patch("/{connection_id}", response_model=ModelConnectionView, responses=_SAVE_RESPONSES)
async def update_connection(
    connection_id: str,
    body: ModelConnectionUpdate,
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionView | Response:
    """Edit, rotate the key of, enable or disable a connection.

    Committed only if every model to verify passes and the connection did not change meanwhile
    (409). A new Base URL needs ``api_key`` in the same request (422
    ``model_connection_key_required``).
    """
    live = require_store(store)
    return await answer_with_progress(
        request, lambda report: _updated(live, user["user_id"], connection_id, body, report)
    )


async def _updated(
    store: _Storage,
    user_id: str,
    connection_id: str,
    body: ModelConnectionUpdate,
    report: ReportProgress | None,
) -> ModelConnectionView:
    row = await _live(store, user_id, connection_id)
    new_key = (
        body.api_key if body.api_key is not None and not _same_key(row, body.api_key) else None
    )
    plan = plan_edit(
        row,
        requested=body.model_dump(exclude_unset=True, exclude={"api_key"}),
        new_key=new_key,
    )
    if "base_url" in plan.changes and body.api_key is None:
        # The saved key never goes to another endpoint. Refused before any check is reserved.
        raise typed_error(
            422,
            "model_connection_key_required",
            "Enter the API key to save a changed Base URL. Nothing was saved.",
        )
    if "models" in plan.changes:
        added = [model for model in plan.changes["models"] if model not in row["models"]]
        await _model_taken(store, user_id, added, other_than=connection_id)
    if plan.verify or plan.changes.get("enabled") is True:
        # Off, nothing may make a connection usable again; disabling, deleting, renaming and
        # removing models still work.
        _require_enabled()
    updated = (
        await _commit_verified(store, user_id, row, plan, report)
        if plan.verify
        else await _commit_unverified(store, user_id, connection_id, plan.changes)
    )
    await invalidate_connection(store, user_id=user_id, connection_id=connection_id)
    return _view(updated)


async def _commit_verified(
    store: _Storage,
    user_id: str,
    row: dict[str, Any],
    plan: EditPlan,
    report: ReportProgress | None = None,
) -> dict[str, Any]:
    """Verify what ``plan`` adds at the endpoint it would use, then commit it guarded by ``row``."""
    name = plan.changes.get("name")
    if name is not None and await _name_taken(store, user_id, name, other_than=row["id"]):
        raise _taken(name)
    fresh = await _verified(
        store,
        user_id,
        base_url=plan.changes.get("base_url", row["base_url"]),
        api_key=plan.new_key if plan.new_key is not None else _key(row),
        models=plan.verify,
        report=report,
    )
    changes = dict(plan.changes)
    if plan.new_key is not None:
        changes["api_key_ciphertext"] = _cipher().encrypt(plan.new_key)
    try:
        updated = await store.model_connections.commit_verified_update(
            user_id=user_id,
            connection_id=row["id"],
            expected=row,
            changes=changes,
            model_checks=edited_checks(row, plan, fresh),
        )
    except ModelConnectionConflict:
        raise _taken(str(name)) from None
    except ModelConnectionModelTaken as taken:
        raise _listed_elsewhere(taken.model, taken.name) from None
    if updated is None:
        await _live(store, user_id, row["id"])
        raise _changed()
    return updated


async def _commit_unverified(
    store: _Storage, user_id: str, connection_id: str, changes: dict[str, Any]
) -> dict[str, Any]:
    """A rename, removed models, enabling or disabling: no provider call."""
    try:
        updated = await store.model_connections.update_model_connection(
            user_id=user_id, connection_id=connection_id, changes=changes
        )
    except ModelConnectionConflict:
        raise _taken(str(changes.get("name"))) from None
    if updated is None:
        await _live(store, user_id, connection_id)
        raise _changed()
    return updated


def _changed() -> HTTPException:
    return typed_error(
        409,
        "model_connection_changed",
        "The connection changed while this was being saved. Nothing was saved; try again.",
    )


def _same_key(row: dict[str, Any], key: str) -> bool:
    """Whether ``key`` is the stored one, so re-entering it rotates nothing."""
    try:
        stored = _cipher().decrypt(str(row["api_key_ciphertext"]))
    except (CredentialCipherError, HTTPException):
        return False
    return hmac.compare_digest(stored.encode(), key.encode())


@router.delete("/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> Response:
    """Delete a connection: its key is erased and its running processes are closed."""
    store = require_store(store)
    await _live(store, user["user_id"], connection_id)
    await store.model_connections.delete_model_connection(
        user_id=user["user_id"], connection_id=connection_id
    )
    await invalidate_connection(store, user_id=user["user_id"], connection_id=connection_id)
    return Response(status_code=204)


def _key(row: dict[str, Any]) -> str:
    try:
        return _cipher().decrypt(row["api_key_ciphertext"])
    except CredentialCipherError:
        raise typed_error(
            503, "model_connections_unconfigured", "The key cannot be read."
        ) from None


async def _listing(store: _Storage, user_id: str, *, base_url: str, api_key: str) -> list[str]:
    """The provider's model ids at ``base_url`` with ``api_key``, for one hourly check.

    Only a failure's category is answered, never what the provider sent.
    """
    reserved = await store.model_connections.reserve_model_connection_checks(
        user_id=user_id, count=1, limit=CHECKS_PER_HOUR, seconds=3600
    )
    if not reserved:
        raise typed_error(
            429,
            "model_connection_check_limit",
            "Too many checks in the last hour. Try again later.",
        )
    try:
        return await discover_models(base_url=base_url, api_key=api_key)
    except CheckStop as stop:
        raise typed_error(
            422, f"model_connection_{stop.category}", CHECK_MESSAGES[stop.category]
        ) from None
    except TimeoutError:
        raise typed_error(
            422, "model_connection_unreachable", CHECK_MESSAGES["unreachable"]
        ) from None


async def _saved_key_for(store: _Storage, user_id: str, connection_id: str, base_url: str) -> str:
    """The owner's stored key, only for the exact Base URL it is saved with."""
    row = await _live(store, user_id, connection_id)
    if base_url != row["base_url"]:
        raise typed_error(
            422,
            "model_connection_key_required",
            "Enter the API key to list models at a changed Base URL.",
        )
    return _key(row)


@router.post("/discover-models", response_model=DiscoveredModels)
async def discover_for_form(
    body: DiscoverModelsRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> DiscoveredModels:
    """List the provider's model ids for the add or edit form, saving nothing.

    With ``connection_id``, the saved key is used only for the Base URL saved with it (422
    ``model_connection_key_required`` otherwise).
    """
    _require_enabled()
    store = require_store(store)
    user_id = user["user_id"]
    api_key = (
        body.api_key
        if body.api_key is not None
        else await _saved_key_for(store, user_id, str(body.connection_id), body.base_url)
    )
    return DiscoveredModels(
        models=await _listing(store, user_id, base_url=body.base_url, api_key=api_key)
    )


def _stored_key(row: dict[str, Any]) -> str:
    """The connection's saved key; raises ``CredentialCipherError`` when it cannot be read."""
    return str(model_connection_cipher().decrypt(str(row["api_key_ciphertext"])))


@router.get("/kept-models", response_model=KeptModelOffers)
async def kept_models(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> KeptModelOffers:
    """The models the sign-in provider keeps for this deployment that the owner could add.

    Writes nothing, runs no model and spends no hourly check; a provider that cannot be read
    offers nothing.
    """
    rows = await require_store(store).model_connections.list_model_connections(
        user_id=user["user_id"]
    )
    offers = await kept_model_offers(rows, key_for=_stored_key)
    return KeptModelOffers(
        offers=[
            KeptModelOfferView(
                connection_id=offer.connection_id,
                connection_name=offer.connection_name,
                models=list(offer.models),
                room=offer.room,
            )
            for offer in offers
        ]
    )


@router.post(
    "/{connection_id}/models", response_model=ModelConnectionView, responses=_VERIFY_RESPONSES
)
async def add_model(
    connection_id: str,
    body: AddModelRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionView:
    """Add one model to the connection's list: an edit that verifies it with the saved key.

    Made against the list as it is now, so it never undoes a change made meanwhile. A full list
    is refused before any check (422 ``model_connection_full``).
    """
    store = require_store(store)
    user_id = user["user_id"]
    row = await _live(store, user_id, connection_id)
    if body.model in row["models"]:
        return _view(row)
    _require_enabled()
    if len(row["models"]) >= MAX_MODELS:
        raise typed_error(
            422,
            "model_connection_full",
            f"This connection already lists {MAX_MODELS} models. Remove one to add another.",
        )
    plan = plan_edit(row, requested={"models": [*row["models"], body.model]}, new_key=None)
    await _model_taken(store, user_id, plan.verify, other_than=connection_id)
    updated = await _commit_verified(store, user_id, row, plan)
    await invalidate_connection(store, user_id=user_id, connection_id=connection_id)
    return _view(updated)


#: What a verified commit compares besides the connection being live
#: (``commit_verified_update``); a model edit raises no revision, so the list and its facts
#: count too.
_GUARDED_COLUMNS = ("credential_revision", "config_revision", "models", "model_checks")


async def _require_unchanged(store: _Storage, user_id: str, row: dict[str, Any]) -> None:
    """Refuse as a guarded commit would once the connection moved on from ``row``: 404 or 409."""
    live = await _live(store, user_id, row["id"])
    if any(live[column] != row[column] for column in _GUARDED_COLUMNS):
        raise _changed()


def _nothing_read(read: EffortRead, stored: dict[str, dict[str, Any]]) -> HTTPException:
    """Why a refresh that could read neither listing wrote nothing, and what helps.

    "Try again later" only when a listing failed in a way that may pass: each retry spends an
    hourly check.
    """
    if read.key_refused(stored):
        return typed_error(
            422,
            "model_connection_key_refused",
            "The provider refused this connection's key. Nothing was changed; update the "
            "key to read the reasoning levels again.",
        )
    if read.lasting():
        return typed_error(
            422,
            "model_connection_listing_unusable",
            "The provider's model list cannot be read at this Base URL. Nothing was "
            "changed; trying again will not help.",
        )
    return typed_error(
        422,
        "model_connection_listing_unavailable",
        "Could not read the provider's model list. Nothing was changed; try again later.",
    )


@router.post("/{connection_id}/refresh-efforts", response_model=RefreshedConnectionView)
async def refresh_efforts(
    connection_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> RefreshedConnectionView:
    """Read again which reasoning levels the provider declares for this connection's models.

    One hourly check, at most two listing requests, no inference. A listing that cannot be read
    keeps the facts last read; when neither can be, nothing is written and the answer is 422:
    ``model_connection_key_refused``, ``model_connection_listing_unusable`` (a retry repeats it)
    or ``model_connection_listing_unavailable`` (a later retry may cure it). 404 or 409 when the
    connection was deleted or changed meanwhile.
    """
    _require_enabled()
    store = require_store(store)
    user_id = user["user_id"]
    row = await _live(store, user_id, connection_id)
    current = kept_checks(row, list(row["models"]))
    if not current:
        raise typed_error(
            409,
            "model_connection_unverified",
            "No model on this connection is verified; save it again to verify it.",
        )
    reserved = await store.model_connections.reserve_model_connection_checks(
        user_id=user_id, count=1, limit=CHECKS_PER_HOUR, seconds=3600
    )
    if not reserved:
        raise typed_error(
            429,
            "model_connection_check_limit",
            "Too many checks in the last hour. Try again later.",
        )
    read = await read_effort_facts(
        base_url=row["base_url"], api_key=_key(row), models=list(current)
    )
    refreshed = refreshed_efforts(current, read.facts)
    if refreshed is None:
        # No commit guards this answer, so check what it would have.
        await _require_unchanged(store, user_id, row)
        raise _nothing_read(read, current)
    updated = await store.model_connections.commit_verified_update(
        user_id=user_id,
        connection_id=row["id"],
        expected=row,
        changes={},
        model_checks=refreshed.checks,
    )
    if updated is None:
        await _live(store, user_id, row["id"])
        raise _changed()
    return RefreshedConnectionView(
        **_view(updated).model_dump(), kept_previous_efforts=refreshed.kept_previous
    )


@router.post(
    "/{connection_id}/recheck",
    response_model=ModelConnectionView,
    responses={
        404: {"description": "No such connection of the owner's, or the model is not on it."},
        409: {"description": "The connection changed meanwhile; nothing was written."},
        **_VERIFY_RESPONSES,
    },
)
async def recheck(
    connection_id: str,
    body: RecheckModelRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionView:
    """Verify one saved model, whose check could not finish, again for one hourly check.

    An API whose check still cannot finish keeps the outcome it had; any other result replaces
    it. Written only when an agent can still use the model (422
    ``model_connection_verification_failed`` otherwise); 404 or 409 when the connection was
    deleted or changed meanwhile.
    """
    _require_enabled()
    store = require_store(store)
    user_id = user["user_id"]
    row = await _live(store, user_id, connection_id)
    if body.model not in row["models"]:
        raise typed_error(
            404, "model_connection_model_not_listed", "That model is not on this connection."
        )
    try:
        checks = await recheck_model(
            store.model_connections, user_id=user_id, row=row, api_key=_key(row), model=body.model
        )
    except CheckLimitReached:
        raise typed_error(
            429,
            "model_connection_check_limit",
            "Too many checks in the last hour. Nothing was changed; try again later.",
        ) from None
    except VerificationTimedOut:
        raise typed_error(
            504,
            "model_connection_verification_timeout",
            "Verification took too long. Nothing was changed; try again later.",
        ) from None
    except VerificationRefused as refused:
        await _require_unchanged(store, user_id, row)
        raise verification_failed(
            "The model could not be verified for any agent. Nothing was changed.",
            refused,
        ) from None
    updated = await store.model_connections.commit_verified_update(
        user_id=user_id, connection_id=row["id"], expected=row, changes={}, model_checks=checks
    )
    if updated is None:
        await _live(store, user_id, row["id"])
        raise _changed()
    return _view(updated)

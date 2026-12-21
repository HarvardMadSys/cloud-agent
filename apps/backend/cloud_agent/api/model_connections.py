"""Owner routes for their own model connections.

A connection is the owner's own inference endpoint: a name, a Base URL, an
API key and up to sixteen model ids. Which APIs each model is reached on is
found by verifying it, and verification happens before anything is saved:
creating a connection, and an edit that changes its key or Base URL or adds
models, verifies the models it would list inside the same request and writes
nothing unless every one has an agent that can use it
(``application.model_connection_save``). There is no unverified connection
and no manual declaration of APIs. The key is write-only: it is encrypted
before it is stored, no owner route answers it, and a validation failure
answers which field was wrong without echoing what was sent. No route here
sends a saved key to any Base URL but the one it was saved with: an edit to
another Base URL, like a listing at one, must bring the key itself. Every
response is ``no-store``.

A verification calls the owner's provider with their key: at most three native
checks of two requests per model, each model reserving one of the owner's
hourly checks atomically across replicas before any call. Changing the key or
Base URL replaces every model's verification; that, disabling or deleting a
connection closes every member process still running on its old state. A field
sent with its stored value changes nothing, and a rename, removing models,
enabling or disabling makes no provider call.

Which reasoning levels each model takes is read from the provider's own model
listings (``application.model_connection_efforts``): inside every verifying
save, and on the owner's ``refresh-efforts`` for a saved connection, which
spends one hourly check, makes at most two listing requests and no inference,
changes nothing else and closes no process.

A model whose check could not finish -- the provider rate limited it, did not
answer in time, failed or broke off its stream -- is not left that way for good: the owner's
``recheck`` verifies that one saved model again with the saved key, for one
hourly check, and an API it still cannot finish keeps what it had
(``model_connection_save.recheck_model``). It closes no process.

Listing a provider's model ids (``discover-models``) is a convenience for
filling in the form, before or after a connection exists. It writes nothing,
spends one hourly check, and says nothing about whether a listed model works:
an id the owner picks is verified like any other when the form is saved.

What the sign-in provider keeps for this deployment (``kept-models``) is
offered the same way: models its listing shows a connection's saved key with
the deployment's secret and not without it, that none of the owner's
connections lists yet (``application.kept_models``). Reading it writes
nothing, runs no model and spends no hourly check. The owner adds one with
``POST /{connection_id}/models``, an edit that verifies that one model like
any added model.
"""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING, Any, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute, encodable_json_response
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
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
    from cloud_agent.application.model_connection_efforts import EffortRead
    from cloud_agent.ports import HostPoolRepository, ModelConnectionRepository


class _ConnectionRoute(SensitiveRoute):
    """Answer which field was invalid and why, never the value that was sent."""

    def domain_response(self, exc: Exception) -> JSONResponse | None:
        if not isinstance(exc, ModelConnectionAccessEnded):
            return None
        return JSONResponse(
            status_code=403,
            content={
                "detail": {
                    "error": {
                        "type": "model_connection_access_ended",
                        "message": "Agent access ended while the connection was being saved. "
                        "Nothing was saved.",
                    }
                }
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
        return encodable_json_response(
            {
                "error": {
                    "type": "invalid_model_connection",
                    "message": fields[0]["message"] if fields else "Check the connection fields.",
                    "fields": fields,
                }
            },
            status_code=422,
        )


router = APIRouter(
    prefix="/v1/agent/model-connections", tags=["model-connections"], route_class=_ConnectionRoute
)


class _Storage(Protocol):
    model_connections: ModelConnectionRepository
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
    """Change some fields; an omitted field keeps its value. ``api_key`` rotates the key.

    A new key or Base URL, or an added model, is verified before it is saved.
    A new Base URL needs ``api_key`` too: a saved key never goes to another Base URL.
    """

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

    ``supported`` with its ``levels``; ``unsupported``; or ``unknown`` with a
    ``reason`` (``not_read``: never read, ``listing_unavailable``,
    ``not_listed``, ``not_declared``). Unknown offers Auto only.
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

    ``status`` is ``ready``, ``failed``, ``unsupported`` or (a backstop that a
    saved model never shows) ``unverified``; ``runtimes`` are the agents a task
    may run it with now, exactly what the execution gates accept. ``paths``
    and ``protocols`` are read-only diagnostics.
    """

    model: str
    status: Literal["ready", "unverified", "failed", "unsupported"]
    category: str | None = None
    message: str = ""
    runtimes: list[str]
    paths: list[AgentPathView] = Field(default_factory=list)
    protocols: dict[str, ProtocolResultView] = Field(default_factory=dict)
    #: Each agent a verified model has no path for, with the APIs whose checks
    #: it needed (its own, then the upstream the helper translates it onto):
    #: their ``protocols`` results say why.
    unavailable: dict[str, list[str]] = Field(default_factory=dict)
    checked_at: str | None = None
    #: Per API, what the provider declared about reasoning levels.
    efforts: dict[str, EffortFactView] = Field(default_factory=dict)
    #: When the listings were last asked. A fact a refresh kept because its
    #: listing could not be read is older (``refreshed_efforts``).
    efforts_checked_at: str | None = None
    #: Per agent in ``runtimes``, the levels a turn may run at besides Auto:
    #: ``efforts`` of the API that agent's turn calls, narrowed to what its CLI
    #: can send. The composer offers exactly these (``model_efforts`` in
    #: ``/config``).
    agent_efforts: dict[str, ModelEffortOffer] = Field(default_factory=dict)


class VerificationRefusal(BaseModel):
    """Why a save was refused: every verified model's status; nothing was written."""

    type: Literal["model_connection_verification_failed"]
    message: str
    models: list[ModelStatusView]


class VerificationRefusalBody(BaseModel):
    """The 422 a save answers when a model it would list has no usable agent."""

    error: VerificationRefusal


class ModelConnectionView(BaseModel):
    """A connection as its owner sees it: everything but the key."""

    id: str
    name: str
    base_url: str
    models: list[str]
    enabled: bool
    #: Always true for a live connection; the key itself is never answered.
    has_api_key: bool
    #: Every agent at least one listed model can run with now.
    runtimes: list[str]
    model_status: list[ModelStatusView]
    created_at: str
    updated_at: str
    #: Whether turns on it go through the model relay with the deployment's
    #: secret: its Base URL is on the sign-in provider's origin while the
    #: secret is set. Only such a connection, enabled, is offered the models
    #: the provider keeps for this deployment (``kept-models``), so every
    #: answer that changes a connection says whether it now may be.
    relayed: bool = False


class RefreshedConnectionView(ModelConnectionView):
    """A connection as a refresh of its reasoning levels left it.

    ``kept_previous_efforts`` is true when a model listing the provider
    answered at an earlier read could not be read this time, so what it said
    then was kept for its APIs: the levels it declared, or that it declared
    none or did not list the model. False when every listing was read, or
    when the one that failed could not be read before either.
    """

    kept_previous_efforts: bool = False


class ModelConnectionList(BaseModel):
    """The owner's connections, and whether this deployment can store keys at all."""

    configured: bool
    #: Whether the deployment has turned connections on. Off, existing ones
    #: are listed and can be disabled or deleted, but not added or re-enabled.
    enabled: bool = True
    #: How many models one owner may verify (or discover) per hour.
    checks_per_hour: int = CHECKS_PER_HOUR
    #: How many models one connection may list.
    max_models: int = MAX_MODELS
    connections: list[ModelConnectionView]
    #: The model provider the owner can create or link an account at for a key,
    #: saved as a new connection (``/v1/agent/model-sign-in``); absent when the
    #: deployment offers none or a connection already uses that provider.
    sign_in: ModelSignInOffer | None = None


class DiscoveredModels(BaseModel):
    """The ids a provider's ``GET /models`` listed; a convenience, not a check."""

    models: list[str]


class KeptModelOfferView(BaseModel):
    """Models the sign-in provider keeps for this deployment that a connection could add."""

    connection_id: str
    connection_name: str
    models: list[str]
    #: How many more models the connection can list now.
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

    Exactly one of ``api_key`` (the key the owner just entered) and
    ``connection_id`` (the owner's saved connection, whose stored key is used
    only while ``base_url`` is still that connection's Base URL). A key that
    was entered is never replaced by a stored one.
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
    """Refuse a model another of the owner's connections lists, before spending a check.

    Each model id is on one of the owner's connections at most, so the
    composer never lists one name twice.
    """
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    taken = taken_model(models, rows, other_than=other_than)
    if taken is None:
        return
    model, name = taken
    raise HTTPException(
        409,
        {
            "error": {
                "type": "model_connection_model_taken",
                "message": f"{model} is already on your connection {name}.",
                "taken": {"model": model, "connection": name},
            }
        },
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


async def _verified(
    store: _Storage, user_id: str, *, base_url: str, api_key: str, models: list[str]
) -> dict[str, dict[str, Any]]:
    """Every model's facts at this endpoint, or the HTTP refusal that saves nothing."""
    try:
        return await verify_for_save(
            store.model_connections,
            user_id=user_id,
            base_url=base_url,
            api_key=api_key,
            models=models,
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
        raise HTTPException(
            422,
            {
                "error": {
                    "type": "model_connection_verification_failed",
                    "message": "A model could not be verified for any agent. Nothing was saved.",
                    "models": [
                        ModelStatusView(**status).model_dump() for status in refused.statuses
                    ],
                }
            },
        ) from None


async def _name_taken(store: _Storage, user_id: str, name: str, *, other_than: str = "") -> bool:
    """Whether another live connection of the owner has ``name``, before spending a check."""
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    return any(row["name"].lower() == name.lower() and row["id"] != other_than for row in rows)


@router.post("", response_model=ModelConnectionView, status_code=201, responses=_VERIFY_RESPONSES)
async def create_connection(
    body: ModelConnectionCreate,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionView:
    """Verify every model, then add the connection; nothing is stored if one fails.

    The key is encrypted only after verification succeeds, so a refused
    create leaves no connection and no key behind.
    """
    _require_enabled()
    store = require_store(store)
    cipher = _cipher()
    if await _name_taken(store, user["user_id"], body.name):
        raise _taken(body.name)
    await _model_taken(store, user["user_id"], body.models)
    checks = await _verified(
        store, user["user_id"], base_url=body.base_url, api_key=body.api_key, models=body.models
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
    return _view(row)


@router.patch("/{connection_id}", response_model=ModelConnectionView, responses=_VERIFY_RESPONSES)
async def update_connection(
    connection_id: str,
    body: ModelConnectionUpdate,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionView:
    """Edit, rotate the key of, enable or disable a connection.

    A new key or Base URL verifies every model the connection would list, and
    added models are verified; the edit is committed only if all pass and the
    connection did not change meanwhile (409), so a failure leaves the
    previous configuration, key, results and running processes as they were.
    A new Base URL needs ``api_key`` in the same request, the saved key or
    another: the saved key never goes to an endpoint it was not saved with,
    so without one the edit is refused before any check or provider call
    (422 ``model_connection_key_required``). A field sent with the value it
    already has is not a change: a rename keeps the credential, every running
    process and every model's verification.
    """
    store = require_store(store)
    user_id = user["user_id"]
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
        # An edited Base URL is a different endpoint: the saved key never goes
        # there, not even to verify it (as in ``_saved_key_for``). Refused
        # before any check is reserved or any provider is called.
        raise typed_error(
            422,
            "model_connection_key_required",
            "Enter the API key to save a changed Base URL. Nothing was saved.",
        )
    if "models" in plan.changes:
        added = [model for model in plan.changes["models"] if model not in row["models"]]
        await _model_taken(store, user_id, added, other_than=connection_id)
    if plan.verify or plan.changes.get("enabled") is True:
        # Turning the feature off stops anything that would make a connection
        # usable again; disabling, deleting, renaming and removing models still work.
        _require_enabled()
    updated = (
        await _commit_verified(store, user_id, row, plan)
        if plan.verify
        else await _commit_unverified(store, user_id, connection_id, plan.changes)
    )
    await invalidate_connection(store, user_id=user_id, connection_id=connection_id)
    return _view(updated)


async def _commit_verified(
    store: _Storage, user_id: str, row: dict[str, Any], plan: EditPlan
) -> dict[str, Any]:
    """Verify what ``plan`` adds at the endpoint it would use, then commit it guarded by ``row``."""
    name = plan.changes.get("name")
    if name is not None and await _name_taken(store, user_id, name, other_than=row["id"]):
        raise _taken(name)
    models = list(plan.changes.get("models", row["models"]))
    fresh = await _verified(
        store,
        user_id,
        base_url=plan.changes.get("base_url", row["base_url"]),
        api_key=plan.new_key if plan.new_key is not None else _key(row),
        models=plan.verify,
    )
    checks = fresh if plan.endpoint_changed else {**kept_checks(row, models), **fresh}
    changes = dict(plan.changes)
    if plan.new_key is not None:
        changes["api_key_ciphertext"] = _cipher().encrypt(plan.new_key)
    try:
        updated = await store.model_connections.commit_verified_update(
            user_id=user_id,
            connection_id=row["id"],
            expected=row,
            changes=changes,
            model_checks=checks,
        )
    except ModelConnectionConflict:
        raise _taken(str(name)) from None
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
    """Delete a connection: its key is erased and its running processes are closed.

    Turns that name it are refused as deleted from now on, never moved elsewhere.
    """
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
    """The provider's model ids at ``base_url`` with ``api_key``; nothing is written.

    One of the owner's hourly checks is reserved, atomically across replicas,
    before the provider is called. Only a failure's category is answered,
    never what the provider sent.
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
        # An edited Base URL is a different endpoint: the saved key never goes there.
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

    With ``api_key``, the listing uses exactly that key at ``base_url``. With
    ``connection_id``, it uses the owner's saved key, and only when
    ``base_url`` is the one saved with it (422 ``model_connection_key_required``
    otherwise). Same bounds as verification: public IPv4 HTTPS, pinned, no
    redirects, a bounded read, at most two requests and one hourly check. The
    listing implies nothing about whether a model works; a picked id is
    verified when the form is saved.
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

    For the owner's live, enabled connections on the provider's origin while
    the deployment's secret is set: each model the provider lists for the
    saved key with the secret and not without it, and that none of the
    owner's connections lists (``application.kept_models``). Writes nothing,
    runs no model and spends no hourly check; each connection's provider is
    read at most once in a while, and a provider that cannot be read offers
    nothing. Adding one is ``POST /{connection_id}/models``.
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

    What an offered model's Add button sends (``kept-models``). It is the edit
    that sends the list with this model added, made against the list as it is
    now, so it never undoes a change made meanwhile. A model already listed
    changes nothing and calls no provider. Otherwise the model is verified at
    the connection's saved Base URL with its saved key, which spends one
    hourly check, and added only if an agent can use it; a list already full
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
#: (``commit_verified_update``): a new key or Base URL and a disable raise a
#: revision; a model edit raises none, so the list and its facts count too.
_GUARDED_COLUMNS = ("credential_revision", "config_revision", "models", "model_checks")


async def _require_unchanged(store: _Storage, user_id: str, row: dict[str, Any]) -> None:
    """Refuse as a guarded commit would once the connection moved on from ``row``.

    404 once it is deleted, 409 once it changed: an answer about ``row`` would
    speak of a key, models or a connection that are no longer this one's.
    """
    live = await _live(store, user_id, row["id"])
    if any(live[column] != row[column] for column in _GUARDED_COLUMNS):
        raise _changed()


def _nothing_read(read: EffortRead, stored: dict[str, dict[str, Any]]) -> HTTPException:
    """Why a refresh that could read neither listing wrote nothing, and what helps.

    ``stored`` is the check entries the refresh read for, which say which
    listing answered this key here before. "Try again later" only when a
    listing failed in a way that may pass: each retry spends an hourly check.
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

    For a connection saved before these were read, or after the provider
    changed what it declares. With the saved key at the saved Base URL: one of
    the owner's hourly checks, at most two listing requests, no inference.
    Only the effort facts of models verified at the connection's current state
    are written, and only while it is still that state (409 otherwise). A
    listing that cannot be read changes nothing it describes: its APIs keep
    the facts last read, and ``kept_previous_efforts`` says so when that
    listing was read before. When neither listing can be read, nothing is
    written and the check is spent. A connection deleted or changed meanwhile
    answers 404 or 409, as for a write. Otherwise it answers 422:
    ``model_connection_key_refused`` when the provider refused the key, from
    both listings (401 or 403) or with a 401 from one that answered it before,
    which a new key fixes and a retry does not;
    ``model_connection_listing_unusable`` when each listing failed in a way a
    retry repeats (no listing, a refusal, a redirect, an address that cannot
    be used, a rejected request, an answer too large);
    and ``model_connection_listing_unavailable`` when one failed in a way
    that may pass (a timeout, a 5xx, a rate limit, an unexpected status, or
    an answer that is not a model list, as some gateways send a passing error
    with a 200), which a later retry may cure. Nothing else changes and no running process
    is closed: a turn re-checks its level when it is claimed.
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
    """Verify one saved model again, with the saved key at the saved Base URL.

    For a model whose check could not finish when it was saved: the provider
    rate limited it, did not answer in time, failed (5xx) or broke off its
    stream, which says nothing about the API and keeps it from the agents
    that need it. It
    spends one of the owner's hourly checks (429 past them) and runs the
    model's three native checks and the two listings, as a save does for one
    model, within a save's deadline (504). An API whose check still cannot
    finish keeps the outcome it had; any other result replaces it, so a
    re-check can also find that an API stopped working. The model's facts are
    written only while the connection is still as it was read (404 once
    deleted, 409 once changed) and only when an agent can still use the model
    (422 ``model_connection_verification_failed`` with its status otherwise,
    and nothing written). No other model's facts change, nothing else is
    written and no process is closed: a later turn is planned on the new facts.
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
        raise HTTPException(
            422,
            {
                "error": {
                    "type": "model_connection_verification_failed",
                    "message": "The model could not be verified for any agent. "
                    "Nothing was changed.",
                    "models": [
                        ModelStatusView(**status).model_dump() for status in refused.statuses
                    ],
                }
            },
        ) from None
    updated = await store.model_connections.commit_verified_update(
        user_id=user_id, connection_id=row["id"], expected=row, changes={}, model_checks=checks
    )
    if updated is None:
        await _live(store, user_id, row["id"])
        raise _changed()
    return _view(updated)

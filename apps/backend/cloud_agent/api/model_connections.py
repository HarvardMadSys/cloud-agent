"""Owner routes for their own model connections.

Verification happens before anything is saved, inside the same request, so there is no
unverified connection. The key is write-only: encrypted before it is stored, answered by no
route, never echoed by a validation failure, and sent to no Base URL but the one it was saved
with. Each check of a model, or listing, reserves one of the owner's hourly checks atomically
across replicas before any provider call. A change of key or Base URL, disabling and deleting
close every member process still running on the old state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._progress_answer import answer_with_progress
from cloud_agent.api._sensitive_routes import SensitiveRoute, encodable_422
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import as_http_exception, error_detail
from cloud_agent.application.model_connection_check import CHECKS_PER_HOUR
from cloud_agent.application.model_connection_service import verification_refused
from cloud_agent.application.model_connection_status import connection_statuses
from cloud_agent.application.model_connections import (
    model_connection_cipher,
    model_connections_enabled,
)
from cloud_agent.application.model_sign_in import sign_in_offer
from cloud_agent.application.model_sign_in_secret import keeps_key_from_sandbox
from cloud_agent.application.owner_model_connections import OwnerModelConnections
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.model_connections import (
    ModelConnectionInvalid,
    clean_base_url,
    clean_models,
    clean_name,
)
from cloud_agent.schemas.config import ModelSignInOffer
from cloud_agent.schemas.model_connections import ModelStatusView
from cloud_agent_shared.model_connections import (
    MAX_API_KEY_CHARS,
    MAX_MODELS,
    valid_api_key,
)

if TYPE_CHECKING:
    from fastapi.responses import JSONResponse

    from cloud_agent.application.model_connection_check import ReportProgress
    from cloud_agent.application.model_connection_save import VerificationRefused
    from cloud_agent.ports import HostPoolRepository, ModelConnectionRepository, ResidencyRepository


class _ConnectionRoute(SensitiveRoute):
    """Answer which field was invalid and why, never the value that was sent."""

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
    return as_http_exception(verification_refused(message, refused.statuses))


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


def _connections(store: _Storage | None, user: dict[str, Any]) -> OwnerModelConnections:
    return OwnerModelConnections(require_store(store), user["user_id"])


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


@router.post("", response_model=ModelConnectionView, status_code=201, responses=_SAVE_RESPONSES)
async def create_connection(
    body: ModelConnectionCreate,
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> ModelConnectionView | Response:
    """Verify every model, then add the connection; nothing is stored if one fails."""
    OwnerModelConnections.require_enabled()
    connections = _connections(store, user)

    async def created(report: ReportProgress | None) -> ModelConnectionView:
        return _view(await connections.create(**body.model_dump(), report=report))

    return await answer_with_progress(request, created, status_code=201)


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
    connections = _connections(store, user)
    requested = body.model_dump(exclude_unset=True, exclude={"api_key"})

    async def updated(report: ReportProgress | None) -> ModelConnectionView:
        return _view(
            await connections.edit(
                connection_id, requested=requested, api_key=body.api_key, report=report
            )
        )

    return await answer_with_progress(request, updated)


@router.delete("/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> Response:
    """Delete a connection: its key is erased and its running processes are closed."""
    await _connections(store, user).delete(connection_id)
    return Response(status_code=204)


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
    OwnerModelConnections.require_enabled()
    models = await _connections(store, user).listed_models(
        base_url=body.base_url, api_key=body.api_key, connection_id=body.connection_id
    )
    return DiscoveredModels(models=models)


@router.get("/kept-models", response_model=KeptModelOffers)
async def kept_models(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _Storage | None = Depends(get_storage),
) -> KeptModelOffers:
    """The models the sign-in provider keeps for this deployment that the owner could add.

    Writes nothing, runs no model and spends no hourly check; a provider that cannot be read
    offers nothing.
    """
    offers = await _connections(store, user).kept_offers()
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
    return _view(await _connections(store, user).add_model(connection_id, body.model))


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
    OwnerModelConnections.require_enabled()
    row, kept_previous = await _connections(store, user).refresh_efforts(connection_id)
    return RefreshedConnectionView(**_view(row).model_dump(), kept_previous_efforts=kept_previous)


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
    OwnerModelConnections.require_enabled()
    return _view(await _connections(store, user).recheck(connection_id, body.model))

"""Owner-only display profile editing and the account's read-only email."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, get_args

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from cloud_agent.accounts.directory import LocalOwnerDirectory, OwnerDirectoryError
from cloud_agent.api._admitted_bodies import AdmittedBodyRoute
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.api.deps import get_owner_directory, get_storage, require_store
from cloud_agent.api.errors import error_detail, typed_error
from cloud_agent.profile.user_avatar import account_companion, generate_user_avatar
from cloud_agent.profile.user_profile import (
    MAX_PROFILE_REQUEST_BYTES,
    PROFILE_IMAGE_CHOICE,
    ChooseCompanion,
    CompanionChoice,
    CompanionChoices,
    CompanionResponse,
    ProfileConflict,
    ProfileResponse,
    UpdateProfile,
    sanitize_profile_image,
)
from cloud_agent.schemas.user_profile import CompanionSpecies

if TYPE_CHECKING:
    from cloud_agent.schemas.user_profile import ProfileView
    from cloud_agent.storage.assembly import Storage

#: The type of the 422 that refuses the picture, and nothing else.
IMAGE_REFUSED = "invalid_profile_image"


class _ProfileRoute(SensitiveRoute):
    """Keep submitted personal data out of errors."""

    def validation_response(self, exc: Exception) -> JSONResponse:
        errors = exc.errors() if isinstance(exc, RequestValidationError) else []
        if {tuple(error["loc"][:2]) for error in errors} == {("body", "image_data_url")}:
            return JSONResponse(
                status_code=422,
                content={"detail": error_detail(IMAGE_REFUSED, PROFILE_IMAGE_CHOICE)},
            )
        return JSONResponse(
            status_code=422,
            content={"detail": "Check the profile fields and image size."},
        )


class _SaveProfileRoute(_ProfileRoute, AdmittedBodyRoute):
    """Saving a profile can carry a new picture."""

    admit = staticmethod(require_agent_owner)
    body_limit: ClassVar[int] = MAX_PROFILE_REQUEST_BYTES
    body_name: ClassVar[str] = "A profile request"
    places: ClassVar[str] = "uploads"
    place_wait_s: ClassVar[float] = 30.0
    read_s: ClassVar[float] = 120.0


router = APIRouter(prefix="/v1/agent/profile", tags=["profile"], route_class=_ProfileRoute)


def _companion(user_id: str, chosen: CompanionSpecies | None) -> CompanionResponse:
    return CompanionResponse(
        companion=account_companion(user_id, chosen),
        companion_chosen=chosen is not None,
        companion_data_url=generate_user_avatar(user_id, companion=chosen).data_url,
    )


def _response(saved: ProfileView, *, user_id: str, email: str) -> ProfileResponse:
    """Answer with the saved fields, the email and the account's companion."""
    return ProfileResponse(
        **saved.model_dump(exclude={"companion"}),
        **_companion(user_id, saved.companion).model_dump(),
        email=email,
    )


async def _email(owners: LocalOwnerDirectory, user_id: str) -> str:
    try:
        return await owners.user_email(user_id)
    except OwnerDirectoryError:
        raise HTTPException(
            503, "Account email is temporarily unavailable. Please try again."
        ) from None


@router.get("", response_model=ProfileResponse)
async def read_profile(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    owners: LocalOwnerDirectory = Depends(get_owner_directory),
) -> ProfileResponse:
    """Read the signed-in owner's display profile and current account email."""
    saved = await require_store(store).user_profile.get_user_profile(user_id=user["user_id"])
    email = await _email(owners, user["user_id"])
    return _response(saved, user_id=user["user_id"], email=email)


@router.get("/companions", response_model=CompanionChoices)
async def read_companions(
    user: dict[str, Any] = Depends(require_agent_owner),
) -> CompanionChoices:
    """Draw every companion with this account's pose and expression."""
    return CompanionChoices(
        companions=[
            CompanionChoice(
                companion=species,
                data_url=generate_user_avatar(user["user_id"], companion=species).data_url,
            )
            for species in get_args(CompanionSpecies)
        ]
    )


@router.put("/companion", response_model=CompanionResponse)
async def choose_companion(
    body: ChooseCompanion,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> CompanionResponse:
    """Save the owner's choice.

    The last choice wins. It leaves the profile's revision alone, so a form open on the names
    can still be saved.
    """
    await require_store(store).user_profile.choose_companion(user["user_id"], body.companion)
    return _companion(user["user_id"], body.companion)


async def save_profile(
    body: UpdateProfile,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    owners: LocalOwnerDirectory = Depends(get_owner_directory),
) -> ProfileResponse:
    """Persist names and a sanitized picture at the profile revision the owner read."""
    image = body.image_data_url
    if image is not None:
        try:
            image = await run_in_threadpool(sanitize_profile_image, image)
        except ValueError as exc:
            raise typed_error(422, IMAGE_REFUSED, str(exc)) from None
    # Resolve the read-only field before writing, so an upstream failure cannot report a failed
    # save after having committed it.
    email = await _email(owners, user["user_id"])
    try:
        saved = await require_store(store).user_profile.save_user_profile(
            user_id=user["user_id"],
            first_name=body.first_name,
            last_name=body.last_name,
            expected_revision=body.expected_revision,
            replace_image="image_data_url" in body.model_fields_set,
            image_data_url=image,
        )
    except ProfileConflict:
        raise HTTPException(409, "Your profile changed. Reload it before saving again.") from None
    return _response(saved, user_id=user["user_id"], email=email)


router.add_api_route(
    "",
    save_profile,
    methods=["PATCH"],
    response_model=ProfileResponse,
    responses={
        422: {
            "description": f"The picture was refused (`{IMAGE_REFUSED}`), or another "
            "field is not valid. Nothing was saved."
        }
    },
    route_class_override=_SaveProfileRoute,
)

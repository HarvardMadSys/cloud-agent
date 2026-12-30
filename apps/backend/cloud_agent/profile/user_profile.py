"""Owner-authored display names and sanitized profile pictures."""

from __future__ import annotations

import base64
import binascii
import contextlib
import io
import struct
import unicodedata
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from cloud_agent.schemas.user_profile import (
    CompanionSpecies,  # noqa: TC001 - Pydantic model field.
)
from cloud_agent_shared.storable_fields import DbBigint

MAX_PROFILE_IMAGE_BYTES = 2 * 1024 * 1024
MAX_PROFILE_IMAGE_DATA_URL = 4 * ((MAX_PROFILE_IMAGE_BYTES + 2) // 3) + 32
MAX_PROFILE_REQUEST_BYTES = MAX_PROFILE_IMAGE_DATA_URL + 4096
MAX_PROFILE_IMAGE_PIXELS = 16_000_000
PROFILE_IMAGE_CHOICE = "Choose a PNG, JPEG, or WebP image up to 2 MB."
# What Pillow may call each declared type: many phone cameras save a JPEG that holds several
# pictures (MPO).
_IMAGE_FORMATS = {"image/png": {"PNG"}, "image/jpeg": {"JPEG", "MPO"}, "image/webp": {"WEBP"}}
# The only parsers Pillow may run on an upload: left to choose, it offers the bytes to every format
# it knows before the declared type is checked.
_IMAGE_PARSERS = ("PNG", "JPEG", "WEBP")


class ProfileConflict(ValueError):
    """The profile changed after the owner opened its editor."""


class CompanionResponse(BaseModel):
    """The account's companion, in its plain habitat, and whether the owner chose it."""

    companion: CompanionSpecies
    companion_chosen: bool
    companion_data_url: str


class ProfileResponse(CompanionResponse):
    """The saved profile, the account email and the account's companion."""

    first_name: str
    last_name: str
    image_data_url: str | None
    revision: int
    email: str


class CompanionChoice(BaseModel):
    """One companion as it would look on this account."""

    companion: CompanionSpecies
    data_url: str


class CompanionChoices(BaseModel):
    """Every companion an owner can choose, in the order they are offered."""

    companions: list[CompanionChoice]


class ChooseCompanion(BaseModel):
    """The companion the owner picked."""

    model_config = ConfigDict(extra="forbid", strict=True)

    companion: CompanionSpecies


class UpdateProfile(BaseModel):
    """Save names and optionally replace or remove the profile picture."""

    model_config = ConfigDict(extra="forbid", strict=True)

    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)
    expected_revision: DbBigint = Field(ge=0)
    # Omitted keeps the saved image; null removes it.
    image_data_url: str | None = Field(default=None, max_length=MAX_PROFILE_IMAGE_DATA_URL)

    @field_validator("first_name", "last_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        """Preserve international names while rejecting control characters."""
        if any(unicodedata.category(char) in {"Cc", "Cs"} for char in value):
            raise ValueError("Names must not contain control characters")
        return value.strip()


def sanitize_profile_image(data_url: str) -> str:
    """Decode an allowed image, bound its pixels, and save it again as a PNG of at most 512 by 512.

    Re-encoding removes metadata and trailing payloads.
    """
    prefix, separator, encoded = data_url.partition(",")
    media_type = prefix.removeprefix("data:").removesuffix(";base64")
    if (
        not separator
        or prefix != f"data:{media_type};base64"
        or media_type not in _IMAGE_FORMATS
        or len(data_url) > MAX_PROFILE_IMAGE_DATA_URL
    ):
        raise ValueError(PROFILE_IMAGE_CHOICE)
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > MAX_PROFILE_IMAGE_BYTES:
            raise ValueError("Choose an image up to 2 MB.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=_IMAGE_PARSERS) as source:
                if source.format not in _IMAGE_FORMATS[media_type]:
                    raise ValueError("The image format does not match its file type.")
                if source.width * source.height > MAX_PROFILE_IMAGE_PIXELS:
                    raise ValueError("Choose an image with at most 16 million pixels.")
                source.load()
                # Turning the picture writes its EXIF again, which fails on malformed entries.
                # Once read, the orientation is kept without the data, which is dropped anyway.
                # A PNG or WebP can hold EXIF that cannot be read at all: it turns nothing.
                with contextlib.suppress(SyntaxError, ValueError, struct.error):
                    source.getexif()
                for metadata in ("exif", "Raw profile type exif"):
                    source.info.pop(metadata, None)
                picture = ImageOps.exif_transpose(source).convert("RGBA")
                picture.thumbnail((512, 512), Image.Resampling.LANCZOS)
                clean = Image.new("RGBA", picture.size)
                clean.paste(picture)
                output = io.BytesIO()
                clean.save(output, format="PNG")
        return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    except (
        binascii.Error,
        OSError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise ValueError("Choose a valid PNG, JPEG, or WebP image up to 2 MB.") from exc

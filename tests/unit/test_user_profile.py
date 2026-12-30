"""Profile uploads accept real raster files and retain only bounded image pixels."""

from __future__ import annotations

import base64
import io
import struct
import zlib

import pytest
from PIL import Image, PngImagePlugin, UnidentifiedImageError
from pydantic import ValidationError

from cloud_agent.profile.user_profile import (
    MAX_PROFILE_IMAGE_BYTES,
    UpdateProfile,
    sanitize_profile_image,
)


def picture(format="PNG", size=(40, 20)):
    output = io.BytesIO()
    options = {}
    if format == "PNG":
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Comment", "Private image metadata")
        options["pnginfo"] = metadata
    Image.new("RGB", size, "blue").save(output, format=format, **options)
    return output.getvalue()


def data_url(raw, mime="image/png"):
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


@pytest.mark.parametrize(
    "format,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")]
)
def test_uploaded_images_are_resized_and_metadata_is_removed(format, mime):
    result = sanitize_profile_image(data_url(picture(format, (1000, 500)), mime))
    assert result.startswith("data:image/png;base64,")
    with Image.open(io.BytesIO(base64.b64decode(result.split(",", 1)[1]))) as image:
        assert image.size == (512, 256)
        assert image.format == "PNG"
        assert image.info == {}


def test_a_jpeg_holding_several_pictures_is_accepted_as_its_first():
    # MPO: what many phone cameras save for depth or burst shots, named .jpg.
    output = io.BytesIO()
    first, second = Image.new("RGB", (64, 32), "red"), Image.new("RGB", (64, 32), "blue")
    first.save(output, format="MPO", save_all=True, append_images=[second])
    with Image.open(io.BytesIO(output.getvalue())) as source:
        assert source.format == "MPO"
    result = sanitize_profile_image(data_url(output.getvalue(), "image/jpeg"))
    with Image.open(io.BytesIO(base64.b64decode(result.split(",", 1)[1]))) as image:
        assert image.format == "PNG"
        assert image.size == (64, 32)
        assert image.convert("RGB").getpixel((0, 0))[0] > 200  # the first picture, red


def exif(*entries):
    """EXIF data that turns the picture by 90 degrees, with ``entries`` in front."""
    turned = struct.pack("<HHIHH", 0x0112, 3, 1, 6, 0)
    directory = struct.pack("<H", len(entries) + 1) + b"".join(entries) + turned + bytes(4)
    return b"Exif\0\0II*\0" + struct.pack("<I", 8) + directory


@pytest.mark.parametrize("format", ["PNG", "JPEG", "WEBP"])
@pytest.mark.parametrize(
    "entries",
    [
        pytest.param((), id="well-formed"),
        # ImageWidth, a number, stored as text.
        pytest.param((struct.pack("<HHI4s", 0x0100, 2, 4, b"abc\0"),), id="malformed"),
    ],
)
def test_a_picture_is_turned_upright_whatever_else_its_exif_holds(format, entries):
    output = io.BytesIO()
    sideways = Image.new("RGB", (64, 32), "blue")
    sideways.paste("red", (0, 0, 32, 32))
    sideways.save(output, format=format, exif=exif(*entries))
    result = sanitize_profile_image(data_url(output.getvalue(), f"image/{format.lower()}"))
    with Image.open(io.BytesIO(base64.b64decode(result.split(",", 1)[1]))) as image:
        assert image.size == (32, 64)
        assert image.info == {}
        red, _, blue, _ = image.getpixel((16, 8))
        assert red > 200 > blue  # the left half, now on top


@pytest.mark.parametrize("format", ["PNG", "JPEG", "WEBP"])
@pytest.mark.parametrize("damaged", [b"II*\0", b"not EXIF"])
def test_a_picture_whose_exif_cannot_be_read_is_kept_as_it_lies(format, damaged):
    output = io.BytesIO()
    Image.new("RGB", (64, 32), "red").save(output, format=format, exif=b"Exif\0\0" + damaged)
    result = sanitize_profile_image(data_url(output.getvalue(), f"image/{format.lower()}"))
    with Image.open(io.BytesIO(base64.b64decode(result.split(",", 1)[1]))) as image:
        assert image.size == (64, 32)


def test_a_transparent_colour_stays_transparent():
    output = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(output, format="PNG", transparency=(0, 0, 255))
    result = sanitize_profile_image(data_url(output.getvalue()))
    with Image.open(io.BytesIO(base64.b64decode(result.split(",", 1)[1]))) as image:
        assert image.getpixel((0, 0))[3] == 0


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/avatar.png",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "data:image/png;base64,%%%",
        "data:image/png;base64,",
        "data:image/png;base64,AAAA",
        data_url(picture(), "image/jpeg"),
        data_url(picture("GIF")),
    ],
)
def test_invalid_or_mislabeled_uploads_are_refused(value):
    with pytest.raises(ValueError):
        sanitize_profile_image(value)


def offered_to_other_parsers(monkeypatch):
    """Make every Pillow format but PNG, JPEG and WebP note the bytes it is offered."""
    Image.init()
    offered = []
    for name, (factory, _accept) in list(Image.OPEN.items()):
        if name not in {"PNG", "JPEG", "WEBP"}:

            def decline(prefix, name=name):
                offered.append(name)
                return False

            monkeypatch.setitem(Image.OPEN, name, (factory, decline))
    return offered


def test_no_parser_but_an_accepted_formats_reads_an_upload(monkeypatch):
    """Left to choose, Pillow offers the bytes to every format it knows."""
    accepted = [
        data_url(picture()),
        data_url(picture("JPEG"), "image/jpeg"),
        data_url(picture("WEBP"), "image/webp"),
    ]
    foreign = [
        data_url(picture("GIF")),
        data_url(picture("BMP"), "image/jpeg"),
        data_url(picture("TIFF"), "image/webp"),
        data_url(b"P1\n1 1\n0\n"),
    ]
    gif = picture("GIF")
    offered = offered_to_other_parsers(monkeypatch)
    for value in accepted:
        sanitize_profile_image(value)
    for value in foreign:
        with pytest.raises(ValueError, match="Choose a valid PNG, JPEG, or WebP image"):
            sanitize_profile_image(value)
    assert offered == []
    # Unrestricted, Pillow offers the same bytes to the other formats.
    with pytest.raises(UnidentifiedImageError):
        Image.open(io.BytesIO(gif))
    assert "GIF" in offered


@pytest.mark.parametrize("format", ["BMP", "TIFF"])
def test_a_picture_in_another_format_is_not_identified_at_all(format):
    # Refused as no PNG, JPEG or WebP, not parsed and then found mislabeled.
    with pytest.raises(ValueError, match="Choose a valid PNG, JPEG, or WebP image"):
        sanitize_profile_image(data_url(picture(format)))


def test_rejects_oversized_files_and_pixel_bombs_before_decoding():
    with pytest.raises(ValueError):
        sanitize_profile_image(data_url(b"x" * (MAX_PROFILE_IMAGE_BYTES + 1)))
    raw = picture()
    ihdr = struct.pack(">II", 4001, 4001) + raw[24:29]
    oversized = raw[:16] + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr)) + raw[33:]
    with pytest.raises(ValueError, match="16 million"):
        sanitize_profile_image(data_url(oversized))


def test_names_preserve_unicode_and_email_cannot_be_changed():
    profile = UpdateProfile(first_name="  沐昕  ", last_name="田", expected_revision=0)
    assert profile.first_name == "沐昕"
    assert "image_data_url" not in profile.model_fields_set
    for update in [
        {"first_name": "x\x00y"},
        {"last_name": "a" * 101},
        {"email": "other@example.com"},
        {"expected_revision": True},
    ]:
        with pytest.raises(ValidationError):
            UpdateProfile.model_validate(
                {"first_name": "", "last_name": "", "expected_revision": 0, **update}
            )

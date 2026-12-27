"""Large pictures of a tool result, saved again so that a chat can keep them."""

from __future__ import annotations

import asyncio
import base64
import io
import random
import time

import pytest
from PIL import Image

from cloud_agent.application.process_lane import LaneFailed, ProcessLane
from cloud_agent.mcp import pictures
from cloud_agent.mcp.pictures import (
    MAX_PICTURE_BYTES,
    Picture,
    smaller_picture,
    smaller_pictures,
)


def _encoded(picture: Image.Image, kind: str = "PNG") -> str:
    output = io.BytesIO()
    picture.save(output, kind)
    return base64.b64encode(output.getvalue()).decode()


def _noise(width: int, height: int) -> Image.Image:
    data = random.Random(1).randbytes(3 * width * height)
    return Image.frombytes("RGB", (width, height), data)


def _opened(picture: Picture) -> Image.Image:
    opened = Image.open(io.BytesIO(base64.b64decode(picture.data)))
    assert (opened.format, opened.size) == ("JPEG", picture.size)
    return opened


@pytest.mark.parametrize(
    ("size", "kept"),
    [((600, 500), True), ((2560, 1600), False), ((300, 6000), False)],
    ids=["usual", "large", "tall"],
)
def test_a_picture_is_saved_within_the_limits(size, kept):
    picture = smaller_picture(_encoded(_noise(*size)))
    assert picture is not None and picture.original == size
    assert len(picture.data) <= MAX_PICTURE_BYTES
    assert max(_opened(picture).size) <= 2000
    assert (picture.size == size) is kept
    assert bool(picture.reduced) is not kept
    if not kept:
        assert picture.reduced.startswith(f"This picture was reduced from {size[0]} by {size[1]}")


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P"])
def test_what_is_transparent_becomes_white(mode):
    clear = Image.new("RGBA", (64, 64), (0, 0, 0, 0)).convert(mode)
    options = {"transparency": 0} if mode == "P" else {}
    output = io.BytesIO()
    clear.save(output, "PNG", **options)
    picture = smaller_picture(base64.b64encode(output.getvalue()).decode())
    assert picture is not None
    assert min(_opened(picture).convert("L").tobytes()) > 250


def test_a_picture_with_16_bits_a_pixel_keeps_what_it_shows():
    """Pillow cuts such values off at 255, which made the whole picture white."""
    values = [10_000 + 5_100 * (row % 2) for row in range(64) for _ in range(64)]
    deep = Image.new("I;16", (64, 64))
    deep.putdata(values)
    picture = smaller_picture(_encoded(deep))
    assert picture is not None and not picture.reduced
    dark, light = _opened(picture).convert("L").getextrema()
    assert (dark, light) == (pytest.approx(10_000 / 257, abs=6), pytest.approx(15_100 / 257, abs=6))


@pytest.mark.parametrize("kind", ["PNG", "WEBP", "GIF"])
def test_an_animation_becomes_its_first_frame_and_says_so(kind):
    output = io.BytesIO()
    frames = [Image.new("RGB", (64, 64), colour) for colour in ("red", "blue", "green")]
    frames[0].save(output, kind, save_all=True, append_images=frames[1:], duration=100)
    picture = smaller_picture(base64.b64encode(output.getvalue()).decode())
    assert picture is not None
    assert picture.reduced == "This is only the first of the 3 frames of an animation."
    red, _green, blue = _opened(picture).getpixel((32, 32))
    assert red > 200 and blue < 50


def test_a_photo_with_a_second_picture_inside_is_no_animation():
    """Many phones save a photo this way (MPO)."""
    output = io.BytesIO()
    photo, inner = (Image.new("RGB", (64, 64), colour) for colour in ("red", "blue"))
    photo.save(output, "MPO", save_all=True, append_images=[inner])
    with Image.open(io.BytesIO(output.getvalue())) as saved:
        assert saved.n_frames == 2
    picture = smaller_picture(base64.b64encode(output.getvalue()).decode())
    assert picture is not None and not picture.reduced


@pytest.mark.parametrize(
    "data",
    [
        "not base64!",
        base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 1000).decode(),
        _encoded(_noise(64, 64))[:2000],
        _encoded(_noise(64, 64), "BMP"),
        _encoded(Image.new("1", (8000, 5000))),
    ],
    ids=["text", "broken", "cut-short", "another-format", "too-many-pixels"],
)
def test_what_cannot_be_made_smaller_is_refused(data):
    assert smaller_picture(data) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [LaneFailed, KeyError])
async def test_only_large_pictures_are_worked_on_and_a_failure_costs_one(failure):
    large = "a" * (MAX_PICTURE_BYTES + 1)
    given: list[str] = []

    class _Lane(ProcessLane[str, Picture | None]):
        async def run(self, given_data: str) -> Picture | None:
            given.append(given_data)
            if len(given) == 1:
                raise failure
            return Picture("b", "image/jpeg", (1, 1), (1, 1)) if len(given) == 2 else None

    content = [
        {"type": "text", "text": large},
        {"type": "image", "data": "small"},
        {"type": "image", "data": large},
        {"type": "image", "data": large},
        {"type": "image", "data": large},
        {"type": "image", "data": None},
        None,
    ]
    lane = _Lane(smaller_picture, deadline_s=1)
    smaller = await smaller_pictures(lane, content, turn=asyncio.Lock())
    assert list(smaller) == [3] and len(given) == 3


@pytest.mark.asyncio
async def test_pictures_that_take_too_long_are_left_as_they_are(monkeypatch):
    monkeypatch.setattr(pictures, "_ANSWER_DEADLINE_S", 0.2)
    lane = ProcessLane(time.sleep, deadline_s=60)
    content = [{"type": "image", "data": "a" * (MAX_PICTURE_BYTES + 1)}]
    turn = asyncio.Lock()
    try:
        async with turn:
            assert await smaller_pictures(lane, content, turn=turn) == {}  # type: ignore[arg-type]
        assert not turn.locked()
    finally:
        lane.close()

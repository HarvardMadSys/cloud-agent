"""A tool's pictures, made small enough to stay in a chat.

A runtime sends every picture of its history again with each model call, and the model relay takes
32 MB for one. Codex 0.174 neither shrinks a picture below 2,048 pixels a side nor drops an old one,
and its chat is over once a request is refused for its size.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import io
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageOps

from cloud_agent.application.process_lane import ProcessLane
from cloud_agent.logging_utils import get_logger

logger = get_logger(__name__)

#: In base64, as it is sent. A chat can hold nearly 128 of these before a request fills the model
#: relay's largest body. A usual screenshot of a page of text has 200 KB.
MAX_PICTURE_BYTES = 256 * 1024
#: The longest side the runtimes themselves send: 2,000 pixels in Claude Code, 2,048 in Codex.
_MAX_SIDE = 2000
#: Read before a picture is decoded: a whole page 1,280 pixels wide may be 25,000 high.
_MAX_PIXELS = 32_000_000
#: The only parsers Pillow may run on what a server sent.
_PARSERS = ("PNG", "JPEG", "WEBP")
_QUALITIES = (85, 70, 55)
#: No smaller side than this: what is left of a picture then says nothing.
_MIN_SIDE = 32
#: For one picture, and for all those of one answer with the time they wait for their turn.
_DEADLINE_S = 5.0
_ANSWER_DEADLINE_S = 30.0


@dataclass(frozen=True)
class Picture:
    """A picture as a tool result carries it, with its size in pixels now and before.

    Of an animation, which had ``frames``, it is the first one.
    """

    data: str
    mime_type: str
    size: tuple[int, int]
    original: tuple[int, int]
    frames: int = 1

    @property
    def reduced(self) -> str:
        """What the model is told of a picture that shows less than it did, else ``""``."""
        notes: list[str] = []
        if self.frames > 1:
            notes.append(f"This is only the first of the {self.frames} frames of an animation.")
        if self.size != self.original:
            before, now = (f"{width} by {height}" for width, height in (self.original, self.size))
            notes.append(
                f"This picture was reduced from {before} pixels to {now}. "
                "For more detail, ask for a part of it."
            )
        return " ".join(notes)


def picture_lane() -> ProcessLane[str, Picture | None]:
    """The process pictures are decoded in: a server chooses their bytes."""
    return ProcessLane(smaller_picture, deadline_s=_DEADLINE_S)


async def smaller_pictures(
    lane: ProcessLane[str, Picture | None], content: Sequence[Any], *, turn: asyncio.Lock
) -> dict[int, Picture]:
    """The pictures of ``content`` over :data:`MAX_PICTURE_BYTES`, made smaller, by their place.

    ``turn`` is held meanwhile: whoever shares it has one picture in the lane at a time. A picture
    that cannot be made smaller, or not in time, is missing.
    """
    large = {
        place: block["data"]
        for place, block in enumerate(content)
        if isinstance(block, Mapping)
        and block.get("type") == "image"
        and isinstance(block.get("data"), str)
        and len(block["data"]) > MAX_PICTURE_BYTES
    }
    smaller: dict[int, Picture] = {}
    if not large:
        return smaller
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(_ANSWER_DEADLINE_S), turn:
            for place, data in large.items():
                try:
                    picture = await lane.run(data)
                except Exception:
                    # The tool has run, whatever a picture of its result does to Pillow.
                    logger.warning(
                        "agent_mcp_picture_failed",
                        extra={"event": "agent_mcp_picture_failed"},
                        exc_info=True,
                    )
                    continue
                if picture is not None:
                    smaller[place] = picture
    return smaller


def smaller_picture(data: str) -> Picture | None:
    """``data``, a picture in base64, saved again within the limits; ``None`` if it cannot be."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(base64.b64decode(data)), formats=_PARSERS) as source:
                if source.width * source.height > _MAX_PIXELS:
                    return None
                # A phone's JPEG may hold a second picture, which makes it no animation.
                animated = source.format in ("PNG", "WEBP")
                frames = getattr(source, "n_frames", 1) if animated else 1
                picture = _on_white(ImageOps.exif_transpose(source))
    except (
        binascii.Error,
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        return None
    original = picture.size
    picture.thumbnail((_MAX_SIDE, _MAX_SIDE), Image.Resampling.LANCZOS)
    while min(picture.size) >= _MIN_SIDE:
        for quality in _QUALITIES:
            output = io.BytesIO()
            picture.save(output, format="JPEG", quality=quality)
            encoded = base64.b64encode(output.getvalue()).decode("ascii")
            if len(encoded) <= MAX_PICTURE_BYTES:
                return Picture(encoded, "image/jpeg", picture.size, original, frames)
        width, height = picture.size
        picture = picture.resize((width * 3 // 4, height * 3 // 4), Image.Resampling.LANCZOS)
    return None


def _on_white(picture: Image.Image) -> Image.Image:
    """``picture`` in 8-bit colours without transparency, as a JPEG holds it."""
    if picture.mode.startswith("I;16"):
        # Pillow would cut every value off at 255, which leaves a white picture.
        picture = picture.point(lambda value: value / 257).convert("L")
        picture.info.pop("transparency", None)
    elif picture.mode in ("I", "F"):
        raise ValueError(f"no known range of values in a picture of mode {picture.mode}")
    if not picture.has_transparency_data:
        return picture.convert("RGB")
    layer = picture.convert("RGBA")
    flat = Image.new("RGB", layer.size, "white")
    flat.paste(layer, mask=layer.getchannel("A"))
    return flat

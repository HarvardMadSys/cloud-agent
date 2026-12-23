"""Reading the SSE frames a client protocol's answer is made of."""

from __future__ import annotations

import json
from typing import Any


def parse_frames(frames: list[str]) -> list[dict[str, Any]]:
    """The JSON payloads of SSE frames, in order: what a client parser reads."""
    payloads: list[dict[str, Any]] = []
    for frame in frames:
        for line in frame.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data and data != "[DONE]":
                    payloads.append(json.loads(data))
    return payloads

"""A request's body, read whole within bounds, for a relay that has to check what it says.

A push to GitHub is not read this way: it can be larger than memory, so it goes on as it comes.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import Request

    from cloud_agent.relays.limits import RelaySlot

#: How long a body may take to arrive: carries the model relay's largest at about two megabits a
#: second.
BODY_DEADLINE_S = 120.0


class BodyTooLarge(Exception):
    """A body larger than the relay reads, by the length it declared or by what arrived."""


class BodyLate(Exception):
    """A body that did not all arrive by its deadline."""


async def whole_body(
    request: Request, slot: RelaySlot | None, *, max_bytes: int, deadline_s: float
) -> bytes:
    """The body as it arrived, counted in ``slot`` on the way, if the relay counts bodies.

    Its size is checked as it arrives too, because ``Content-Length`` is only the sender's claim.
    Raises :class:`BodyTooLarge`, :class:`BodyLate`, or ``RelayBusy`` for one past the bodies that
    the relay may hold.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise BodyTooLarge
    chunks: list[bytes] = []
    size = 0
    try:
        async with asyncio.timeout(deadline_s):
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_bytes:
                    raise BodyTooLarge
                if slot is not None:
                    slot.hold(size)
                chunks.append(chunk)
    except TimeoutError:
        raise BodyLate from None
    return b"".join(chunks)

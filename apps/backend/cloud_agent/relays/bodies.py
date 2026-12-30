"""A request's body, within bounds: read whole for a relay that checks it, or passed on as it comes.

A push to GitHub goes on as it comes, because it can be larger than memory.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import Request

    from cloud_agent.relays.limits import RelaySlot

#: How long a body may take to arrive: carries the model relay's largest at about two megabits a
#: second.
BODY_DEADLINE_S = 120.0
#: How long the sender of a body that goes on as it comes may send nothing, as while git packs.
STREAMED_BODY_IDLE_S = 60.0
#: How long a relay may wait for its sender in all.
STREAMED_BODY_WAIT_S = 3600.0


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


async def arriving(stream: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """The chunks of ``stream``, a body that goes on as it comes, within bounds on its sender.

    Raises :class:`BodyLate` once the sender has sent nothing for :data:`STREAMED_BODY_IDLE_S`, or
    has been waited for :data:`STREAMED_BODY_WAIT_S` in all. Only the wait for its next chunk
    counts, never the time the upstream takes to accept one.
    """
    clock = asyncio.get_running_loop().time
    left = STREAMED_BODY_WAIT_S
    while True:
        asked = clock()
        try:
            async with asyncio.timeout(min(STREAMED_BODY_IDLE_S, left)):
                chunk = await anext(stream, None)
        except TimeoutError:
            raise BodyLate from None
        left -= clock() - asked
        if chunk is None:
            return
        yield chunk

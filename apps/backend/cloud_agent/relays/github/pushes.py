"""A push to GitHub: its ref updates are checked, and its pack goes on as it comes.

A pack can be larger than this process may hold, so no more of a push is kept than its head.
"""

from __future__ import annotations

import asyncio
import contextlib
import zlib
from typing import TYPE_CHECKING

from fastapi.responses import Response
from starlette.requests import ClientDisconnect

from cloud_agent.relays.bodies import arriving
from cloud_agent.relays.github.limits import CHAT_MAX_REFUSED_PUSHES, MAX_REFUSED_PUSHES
from cloud_agent.relays.limits import RelayBusy, RelayLimits
from cloud_agent.source_control.github_relay_policy import (
    MAX_PUSH_COMMAND_BYTES,
    PushRefused,
    RefsRefused,
    check_push_commands,
    push_refusal_answer,
    split_push_commands,
)
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Hashable

    from fastapi import Request
    from starlette.types import Receive, Scope, Send

#: The most of a push, as it arrives, held before its ref updates are whole; it also stops gzip
#: that inflates to nothing from growing what is held without end.
_MAX_PUSH_HEAD_BYTES = 2 * MAX_PUSH_COMMAND_BYTES
#: How long a push's ref updates may take to arrive; git writes them first, before the pack.
_PUSH_HEAD_DEADLINE_S = 60.0
#: The most of a refused push read and discarded: what GitHub takes in one push, and as long as
#: one may take to be sent there.
_MAX_REFUSED_PUSH_BYTES = 2 << 30
_REFUSED_PUSH_DEADLINE_S = 600.0
#: How long it may send nothing meanwhile, as while git packs.
_REFUSED_PUSH_IDLE_S = 60.0
#: The refused pushes being read, which no longer count toward the requests at GitHub.
_REFUSED_PUSHES = RelayLimits(
    name="GitHub", per_residency=CHAT_MAX_REFUSED_PUSHES, total=MAX_REFUSED_PUSHES
)


class PushRefusal(Response):
    """Refuse a push in the form its client asked for in ``head``, what arrived of the push.

    git may still be packing what it pushes. Answered at once, its connection would be idle and
    closed before the pack came, and git would report that instead of the refusal. So ``rest``,
    the body still to come, is read and discarded first. It is answered at once when too many
    pushes of ``chat`` or in all are being read, and when the process is told to stop. The
    request's place at GitHub has been given back by then.
    """

    def __init__(
        self,
        head: bytes,
        reason: str,
        *,
        chat: Hashable = None,
        rest: AsyncGenerator[bytes] | None = None,
    ) -> None:
        super().__init__(
            push_refusal_answer(head, reason),
            status_code=200,
            media_type="application/x-git-receive-pack-result",
        )
        self._chat = chat
        self._rest = rest

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Read what is left of the push, then send the refusal."""
        if self._rest is not None:
            with contextlib.suppress(RelayBusy):
                place = _REFUSED_PUSHES.admit(self._chat)
                try:
                    await _discard(self._rest)
                finally:
                    place.release()
        await super().__call__(scope, receive, send)


async def _discard(rest: AsyncGenerator[bytes]) -> None:
    """Read what is left of a refused push, until it ends or a bound is reached."""
    size = 0
    with contextlib.suppress(TimeoutError, ClientDisconnect, ProcessStopping):
        async with STOP_NOTICE.ends_wait(), asyncio.timeout(_REFUSED_PUSH_DEADLINE_S):
            while size <= _MAX_REFUSED_PUSH_BYTES:
                async with asyncio.timeout(_REFUSED_PUSH_IDLE_S):
                    chunk = await anext(rest, b"")
                if not chunk:
                    break
                size += len(chunk)


async def checked_push_body(request: Request, chat: Hashable) -> AsyncIterator[bytes] | Response:
    """Read a push's ref updates, check them, then forward the body as it came.

    Only a decompressed copy of its head is read. Returns the body to forward, or the refusal of
    the push. The body raises ``BodyLate`` if the rest of it stops arriving.
    """
    stream = request.stream()
    gzip = request.headers.get("content-encoding", "").lower() == "gzip"
    head = bytearray()
    try:
        async with asyncio.timeout(_PUSH_HEAD_DEADLINE_S):
            received = await _push_head(stream, head, gzip=gzip)
    except TimeoutError:
        return PushRefusal(bytes(head), "the push's ref updates took too long to arrive")
    except RefsRefused as exc:
        return PushRefusal(bytes(head), str(exc), chat=chat, rest=stream)
    except PushRefused as exc:
        return PushRefusal(bytes(head), str(exc))

    async def body() -> AsyncIterator[bytes]:
        for chunk in received:
            yield chunk
        async for chunk in arriving(stream):
            yield chunk

    return body()


async def _push_head(stream: AsyncIterator[bytes], plain: bytearray, *, gzip: bool) -> list[bytes]:
    """The chunks of a push as received, through the end of its ref updates.

    ``plain`` gets what arrived, decompressed, also of a push that is refused.
    """
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS) if gzip else None
    received: list[bytes] = []
    size = 0
    # The size at which the head is next worth reading again. It doubles, because each read
    # starts from the first byte, on the loop every chat shares.
    read_at = 0
    read_size = -1

    def ref_updates_checked() -> bool:
        """Whether the whole command section has arrived, and is allowed."""
        nonlocal read_at, read_size
        read_size = len(plain)
        read_at = 2 * read_size
        split = split_push_commands(bytes(plain))
        if split is None:
            return False
        check_push_commands(split[0])
        return True

    async for chunk in stream:
        received.append(chunk)
        size += len(chunk)
        try:
            if inflater is not None:
                # A small body must not inflate to whatever it claims to hold.
                plain += inflater.decompress(chunk, MAX_PUSH_COMMAND_BYTES + 1 - len(plain))
            else:
                plain += chunk
        except zlib.error as exc:
            raise PushRefused("the push body is not valid gzip") from exc
        # Past either bound the ref updates are whole now, or they never will be.
        over = len(plain) > MAX_PUSH_COMMAND_BYTES or size > _MAX_PUSH_HEAD_BYTES
        if len(plain) < read_at and not over:
            continue
        if ref_updates_checked():
            return received
        if over:
            raise PushRefused("the push names more ref updates than this session may send")
    if read_size == len(plain) or not ref_updates_checked():
        raise PushRefused("the push ended before its ref updates did")
    return received

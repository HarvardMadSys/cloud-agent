"""What the model relay holds at once, and the processes that decode the bodies it holds.

Body bytes count until they are handed to the provider.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.application.process_lane import LaneFailed as ReadFailed, ProcessLane
from cloud_agent.domain.model_request import read_model_request
from cloud_agent.relays.limits import (
    MAX_BODY_BYTES_HELD,
    MAX_IN_FLIGHT,
    RESIDENCY_MAX_BODY_BYTES,
    RESIDENCY_MAX_IN_FLIGHT,
    RelayLimits,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.domain.model_request import ModelRequest
    from cloud_agent.relays.limits import RelaySlot

#: The largest request body forwarded: the Messages API takes up to 32 MB.
MAX_BODY_BYTES = 32 * 1024 * 1024
#: A body no larger is decoded on the event loop: about a millisecond at worst.
INLINE_READ_BYTES = 16 * 1024
#: A larger body is decoded in a lane of its own, so another residency's usual ones never wait for
#: it. The slowest shapes of a body this size decode in under half a second.
LARGE_READ_BYTES = 4 * 1024 * 1024
#: How long the lane may spend on one body; the slowest shapes of the largest body decode in
#: under three seconds.
READ_DEADLINE_S = 30.0


__all__ = ["ModelLimits", "ReadFailed", "ReadLane"]


class ReadLane(ProcessLane["bytes", "ModelRequest"]):
    """One process request bodies are decoded in, one at a time, started when first needed.

    A process, not a thread: decoding JSON holds the interpreter lock, and a 32 MB body of empty
    arrays stopped the event loop for over a second.
    """

    def __init__(
        self,
        *,
        reader: Callable[[bytes], ModelRequest] = read_model_request,
    ) -> None:
        """Start nothing until a body needs it; ``reader``, a module's own function, decodes."""
        super().__init__(reader, deadline_s=READ_DEADLINE_S)

    async def read(self, body: bytes) -> ModelRequest:
        """What the relay needs of ``body``, decoded in the lane's process."""
        return await self.run(body)


class ModelLimits(RelayLimits):
    """The model relay's bounds, and the lanes in which it decodes the bodies it holds."""

    def __init__(
        self,
        *,
        per_residency: int = RESIDENCY_MAX_IN_FLIGHT,
        total: int = MAX_IN_FLIGHT,
        residency_body_bytes: int = RESIDENCY_MAX_BODY_BYTES,
        body_bytes: int = MAX_BODY_BYTES_HELD,
        inline_read_bytes: int = INLINE_READ_BYTES,
        large_read_bytes: int = LARGE_READ_BYTES,
        lane: ReadLane | None = None,
        large_lane: ReadLane | None = None,
    ) -> None:
        """Start with nothing in flight; a test passes smaller limits, or its own lanes."""
        super().__init__(
            name="model",
            per_residency=per_residency,
            total=total,
            residency_body_bytes=residency_body_bytes,
            body_bytes=body_bytes,
        )
        self.inline_read_bytes = inline_read_bytes
        self.large_read_bytes = large_read_bytes
        self.lane = lane if lane is not None else ReadLane()
        self.large_lane = large_lane if large_lane is not None else ReadLane()

    async def read(self, slot: RelaySlot, body: bytes) -> ModelRequest:
        """What the relay needs of the ``body`` that ``slot`` counts."""
        if len(body) <= self.inline_read_bytes:
            return read_model_request(body)
        lane = self.lane if len(body) <= self.large_read_bytes else self.large_lane
        async with slot.alone:
            return await lane.read(body)

    def close(self) -> None:
        """End the lanes' processes; nothing else is held past a request."""
        self.lane.close()
        self.large_lane.close()

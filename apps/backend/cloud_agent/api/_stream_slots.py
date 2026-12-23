"""A ceiling on how many event streams one account holds open on this process.

Each keeps reading Postgres while open. In memory and per process, because what it
protects is this process's pool and event loop.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from cloud_agent.api.errors import typed_error
from cloud_agent.settings import SETTINGS_BY_KEY, integer_setting

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_T = TypeVar("_T")

#: Unless ``streams.max_per_user`` says otherwise; room for about a dozen tabs.
DEFAULT_MAX_STREAMS_PER_USER = int(SETTINGS_BY_KEY["streams.max_per_user"].default)

_RETRY_AFTER_S = 5


def max_streams_per_user() -> int:
    """The saved ceiling, or the default for an environment value it cannot use."""
    try:
        configured = integer_setting("streams.max_per_user")
    except ValueError:
        return DEFAULT_MAX_STREAMS_PER_USER
    return configured if configured > 0 else DEFAULT_MAX_STREAMS_PER_USER


class StreamSlot:
    """One open stream's place in its account's count, released exactly once."""

    __slots__ = ("_held", "_owner", "_user_id")

    def __init__(self, owner: StreamSlots, user_id: str) -> None:
        """Record a slot ``owner`` has already counted for ``user_id``."""
        self._owner = owner
        self._user_id = user_id
        self._held = True

    def release(self) -> None:
        """Give the slot back. Idempotent."""
        if self._held:
            self._held = False
            self._owner._release(self._user_id)

    def __del__(self) -> None:
        """Give the slot back when the response's body never started, so ``hold`` never ran."""
        self.release()

    async def hold(self, stream: AsyncIterator[_T]) -> AsyncIterator[_T]:
        """Yield ``stream``'s items, closing it and releasing this slot at the end."""
        try:
            async for item in stream:
                yield item
        finally:
            try:
                aclose = getattr(stream, "aclose", None)
                if aclose is not None:
                    await aclose()
            finally:
                self.release()


class StreamSlots:
    """The open-stream count for every account on this process."""

    def __init__(self) -> None:
        """Start with nothing open."""
        self._open: dict[str, int] = {}

    def acquire(self, user_id: str) -> StreamSlot:
        """Count one more open stream for ``user_id``, or refuse it with a 429."""
        limit = max_streams_per_user()
        held = self._open.get(user_id, 0)
        if held >= limit:
            raise typed_error(
                429,
                "too_many_streams",
                f"This account already has {limit} live updates open. "
                "Close a tab or two and try again.",
                **{"Retry-After": str(_RETRY_AFTER_S)},
            )
        self._open[user_id] = held + 1
        return StreamSlot(self, user_id)

    def _release(self, user_id: str) -> None:
        remaining = self._open.get(user_id, 0) - 1
        if remaining > 0:
            self._open[user_id] = remaining
        else:
            self._open.pop(user_id, None)


STREAM_SLOTS = StreamSlots()

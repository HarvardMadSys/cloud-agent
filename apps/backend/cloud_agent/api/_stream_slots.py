"""A ceiling on how many streams of a kind one account holds open on this process.

An open event stream keeps reading Postgres, and an open workspace download keeps its archive
on the host's disk. A test of an MCP connection and the start of a sign-in to one are counted the
same way: they hold and decode what a server sends. In memory and per process: the packaged
deployment runs one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from cloud_agent.api.errors import typed_error
from cloud_agent.settings import SETTINGS_BY_KEY, integer_setting

if TYPE_CHECKING:
    from collections.abc import AsyncIterable, AsyncIterator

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

    async def hold(self, stream: AsyncIterable[_T]) -> AsyncIterator[_T]:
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
    """The count of one kind of open stream, for every account on this process."""

    def __init__(
        self,
        *,
        limit: int | None = None,
        total: int | None = None,
        error_type: str = "too_many_streams",
        message: str = (
            "This account already has {limit} live updates open. Close a tab or two and try again."
        ),
    ) -> None:
        """Start with nothing open; with no ``limit``, ``streams.max_per_user`` is the ceiling.

        ``total`` is one for all accounts together.
        """
        self._open: dict[str, int] = {}
        self._limit = limit
        self._total = total
        self._error_type = error_type
        self._message = message

    def acquire(self, user_id: str) -> StreamSlot:
        """Count one more open stream for ``user_id``, or refuse it with a 429."""
        limit = self._limit or max_streams_per_user()
        held = self._open.get(user_id, 0)
        if held >= limit or (self._total and sum(self._open.values()) >= self._total):
            raise typed_error(
                429,
                self._error_type,
                self._message.format(limit=limit),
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
#: Two, because a person downloads one workspace at a time and may start it again.
DOWNLOAD_SLOTS = StreamSlots(
    limit=2,
    error_type="too_many_downloads",
    message="This account already has {limit} workspace downloads open. Try again when one ends.",
)
#: One, because the web app tests an account's servers one after another. Four in all, because each
#: can hold about 100 MB of a server's answer while it is checked, on the loop that serves the API.
CONNECTION_TEST_SLOTS = StreamSlots(
    limit=1,
    total=4,
    error_type="too_many_connection_tests",
    message="Another connection test is still running. Try again when it ends.",
)
#: Two, so that a person can start again while a slow server keeps the first one waiting. 32 in all,
#: because each can hold about 7 MB of a server's answers.
MCP_SIGN_IN_SLOTS = StreamSlots(
    limit=2,
    total=32,
    error_type="too_many_mcp_sign_ins",
    message="Too many sign-ins to MCP servers are being started. Try again in a minute.",
)

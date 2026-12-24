"""A stand-in for the control plane's client takes its start fence where the real client does."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


class _Fenced:
    def __init__(self, manager: Any, count_start: Callable[[], Awaitable[int | None]]) -> None:
        self._manager = manager
        self._count_start: Callable[[], Awaitable[int | None]] | None = count_start

    def __getattr__(self, name: str) -> Callable[..., Awaitable[Any]]:
        send = getattr(self._manager, name)

        async def request(*args: Any, **kwargs: Any) -> Any:
            count_start, self._count_start = self._count_start, None
            if count_start is not None:
                await count_start()
            return await send(*args, **kwargs)

        return request


def fenced(manager: Any, count_start: Callable[[], Awaitable[int | None]]) -> Any:
    """What the stand-in's ``with_start_fence`` returns: its next call counts the start first."""
    return _Fenced(manager, count_start)

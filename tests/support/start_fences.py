"""A stand-in for the control plane's client takes its start fence where the real client does."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_shared.contract.call import Call

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


#: The methods of the control plane's client that may start a chat's container, as
#: ``tests/unit/test_start_fence_routes.py`` finds them, besides the calls that say so themselves.
MAY_START = frozenset({"create_terminal", "prepare_environment"})


class _Fenced:
    def __init__(self, manager: Any, count_start: Callable[[], Awaitable[int | None]]) -> None:
        self._manager = manager
        self._count_start: Callable[[], Awaitable[int | None]] | None = count_start

    def __getattr__(self, name: str) -> Any:
        send = getattr(self._manager, name)
        if name not in {"send", "open_stream", *MAY_START}:
            return send

        async def request(*args: Any, **kwargs: Any) -> Any:
            if name in MAY_START or next(arg for arg in args if isinstance(arg, Call)).may_start:
                count_start, self._count_start = self._count_start, None
                if count_start is not None:
                    await count_start()
            return await send(*args, **kwargs)

        return request


def fenced(manager: Any, count_start: Callable[[], Awaitable[int | None]]) -> Any:
    """What the stand-in's ``with_start_fence`` returns: a call that may start counts it first."""
    return _Fenced(manager, count_start)

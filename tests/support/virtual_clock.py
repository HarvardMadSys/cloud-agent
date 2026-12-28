"""An event loop whose waits take no real time."""

from __future__ import annotations

import asyncio
from typing import Any


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop whose waits take no real time, so a check may last as long as a real one."""

    def __init__(self) -> None:
        super().__init__()
        self._virtual = 0.0
        select = self._selector.select

        def skip(timeout: float | None = None) -> Any:
            self._virtual += timeout or 0.0
            return select(0)

        self._selector.select = skip

    def time(self) -> float:
        return self._virtual

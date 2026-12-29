"""The ids a log line would get here and now, and those of each request's access line."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from cloud_agent_shared import log_context
from cloud_agent_shared.log_context import RequestLogContext

if TYPE_CHECKING:
    from httpx import AsyncClient


def ids_now() -> dict[str, Any]:
    """The ids of a line logged by the caller."""
    record = logging.makeLogRecord({})
    log_context.add_to_line(record)
    return {
        name: getattr(record, name)
        for name in log_context.LogIds.__annotations__
        if hasattr(record, name)
    }


class AccessLines:
    """An application as a listener serves it, with the ids of the line uvicorn logs per answer."""

    def __init__(self, app: Any) -> None:
        self._app = RequestLogContext(app)
        self.ids: list[dict[str, Any]] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def answered(message: Any) -> None:
            if message["type"] == "http.response.start":
                self.ids.append(ids_now())
            await send(message)

        await self._app(scope, receive, answered)

    @classmethod
    def of(cls, client: AsyncClient) -> AccessLines:
        """Watch the application that ``client`` calls in this process."""
        transport: Any = client._transport
        transport.app = cls(transport.app)
        return transport.app

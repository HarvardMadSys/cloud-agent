"""The control plane's client in front of the real Sandbox Manager app, with the bytes each one sends.

:class:`ControlPlaneWire` does for the control plane what
:class:`~tests.support.manager_wire.ManagerWire` does for a host's runner.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

import httpx

from cloud_agent.sandbox_manager import sandbox_manager_client
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest
    from fastapi import FastAPI

TOKEN = "sandbox-manager-secret"
#: What every request carries, whatever it asks.
_ALWAYS = {
    "accept",
    "accept-encoding",
    "connection",
    "content-length",
    "host",
    "user-agent",
    "x-agent-log-context",
    "x-agent-workspace-token",
}


class Exchange(NamedTuple):
    """One request as the control plane sent it, and the answer as the app gave it."""

    method: str
    path: str
    body: bytes
    #: The request's headers besides those that every one has.
    sent_with: dict[str, str]
    #: How long the client waits for the answer; ``None`` for a stream, which has no limit.
    timeout_s: float | None
    status: int
    answer: bytes
    #: The answer's headers besides its length.
    answered_as: dict[str, str]


class _Recorded(httpx.AsyncBaseTransport):
    """The app's own transport, which keeps what passes."""

    def __init__(self, app: FastAPI, exchanges: list[Exchange]) -> None:
        self._app = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        self._exchanges = exchanges
        self.change: Callable[[httpx.Headers], object] = lambda _headers: None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["x-agent-workspace-token"] == TOKEN
        answer = await self._app.handle_async_request(request)
        self.change(answer.headers)
        body = await answer.aread()
        answered_as = dict(answer.headers)
        answered_as.pop("content-length", None)
        self._exchanges.append(
            Exchange(
                method=request.method,
                path=request.url.raw_path.decode(),
                body=await request.aread(),
                sent_with={k: v for k, v in request.headers.items() if k not in _ALWAYS},
                timeout_s=request.extensions["timeout"]["read"],
                status=answer.status_code,
                answer=body,
                answered_as=answered_as,
            )
        )
        # Not read yet, as a stream's caller reads it itself.
        return httpx.Response(
            answer.status_code, stream=httpx.ByteStream(body), headers=answer.headers
        )


class ControlPlaneWire:
    """A client whose requests ``app`` answers, and every exchange between the two."""

    def __init__(self, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.exchanges: list[Exchange] = []
        # Not entered: these tests need no lifespan, which would look for Docker.
        transport = self._transport = _Recorded(app, self.exchanges)
        # A stream opens a connection of its own.
        monkeypatch.setattr(sandbox_manager_client, "manager_transport", lambda: transport)
        self._http = httpx.AsyncClient(transport=transport, base_url="http://sandbox_manager")
        self.client = SandboxManagerClient("http://sandbox_manager", TOKEN, client=self._http)

    async def raw(self, method: str, path: str, body: dict[str, Any] | None = None) -> None:
        """Send a request that the client itself would not send."""
        await self._http.request(
            method, path, json=body, headers={"x-agent-workspace-token": TOKEN}
        )

    def change_answers(self, change: Callable[[httpx.Headers], object]) -> None:
        """Let ``change`` make of each answer's headers what a host of another build sends."""
        self._transport.change = change

    def last(self) -> Exchange:
        """The newest exchange."""
        return self.exchanges[-1]

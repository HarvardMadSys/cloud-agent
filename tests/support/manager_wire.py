"""The runner's client in front of the real Sandbox Manager app, with the bytes each one sends.

:class:`ManagerWire` hands every request of a real :class:`SandboxManagerClient` to the app in this
process and keeps the request and its answer, so a test can state both byte for byte.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple
from unittest import mock

import httpx
from fastapi.testclient import TestClient

from cloud_agent_host import sandbox_manager_client
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient

if TYPE_CHECKING:
    from collections.abc import Callable

    from anyio.abc import BlockingPortal
    from fastapi import FastAPI

TOKEN = "sandbox-manager-secret"


class Exchange(NamedTuple):
    """One request as the client sent it, and the answer as the app gave it."""

    method: str
    path: str
    body: bytes
    #: The request's ``Content-Type``, if it has one.
    sent_as: str | None
    #: How long the client waits for the answer.
    timeout_s: float | None
    status: int
    answer: bytes
    #: The answer's headers besides its length.
    answered_as: dict[str, str]


def client_over(
    handler: Callable[[httpx.Request], httpx.Response], *, timeout: float = 5.0
) -> SandboxManagerClient:
    """The client as the host builds it, over a transport that calls ``handler``."""
    build = sandbox_manager_client.SharedClient

    def over_handler(**kwargs: Any) -> httpx.Client:
        return build(transport=httpx.MockTransport(handler), **kwargs)

    with mock.patch.object(sandbox_manager_client, "SharedClient", over_handler):
        return SandboxManagerClient("http://sandbox_manager", TOKEN, timeout=timeout)


class ManagerWire:
    """A client whose requests ``app`` answers, and every exchange between the two.

    Each request gets an event loop of its own, unless a ``portal`` names one for all of them.
    """

    def __init__(
        self, app: FastAPI, *, timeout: float = 5.0, portal: BlockingPortal | None = None
    ) -> None:
        self.app = app
        self.exchanges: list[Exchange] = []
        # Not entered: these tests need no lifespan, which would look for Docker.
        self._http = TestClient(app, raise_server_exceptions=False)
        self._http.portal = portal
        self.client = client_over(self._forward, timeout=timeout)

    def _forward(self, request: httpx.Request) -> httpx.Response:
        answer = self._http.request(
            request.method,
            request.url.raw_path.decode(),
            content=request.content,
            headers=request.headers,
        )
        answered_as = dict(answer.headers)
        answered_as.pop("content-length", None)
        self.exchanges.append(
            Exchange(
                method=request.method,
                path=request.url.raw_path.decode(),
                body=request.content,
                sent_as=request.headers.get("content-type"),
                timeout_s=request.extensions["timeout"]["read"],
                status=answer.status_code,
                answer=answer.content,
                answered_as=answered_as,
            )
        )
        return httpx.Response(answer.status_code, content=answer.content, headers=answer.headers)

    def last(self) -> Exchange:
        """The newest exchange."""
        return self.exchanges[-1]

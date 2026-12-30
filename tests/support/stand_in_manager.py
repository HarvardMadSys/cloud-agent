"""An app on a real port, and a sandbox manager's credential check on one."""

from __future__ import annotations

import contextlib
import threading
import time
from typing import TYPE_CHECKING, Any

import uvicorn
from fastapi import Depends, FastAPI

from cloud_agent_host.manager_api.context import authenticator

if TYPE_CHECKING:
    from collections.abc import Iterator


@contextlib.contextmanager
def serving(app: FastAPI) -> Iterator[uvicorn.Server]:
    """``app`` on a port of its own, without its lifespan."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, lifespan="off")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "the app did not start"
        time.sleep(0.01)
    try:
        yield server
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def address(server: uvicorn.Server) -> str:
    """Where ``server`` listens."""
    return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


@contextlib.contextmanager
def stand_in_manager(credential: str) -> Iterator[str]:
    """The address of a manager that checks ``credential`` as the product's does, and does no more."""
    app = FastAPI(dependencies=[Depends(authenticator(credential))])

    @app.api_route("/{path:path}", methods=["GET", "POST", "DELETE"])
    async def anything(path: str) -> dict[str, Any]:
        known = {"sandbox_id": "asbx_test", "member_count": 1}
        return {"ok": True, "suspended": 0, "resumed": 0, **known}

    with serving(app) as server:
        yield address(server)

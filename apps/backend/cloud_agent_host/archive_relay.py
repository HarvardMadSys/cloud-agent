"""The sandbox manager's one way to the control plane: having archive requests signed.

The sandbox manager runs every archive transfer, but holds neither an S3
credential nor this host's control-plane credential, the ``aht.`` the runner
enrolled for. The control plane signs a host's archive requests only when that
credential authenticates them
(:mod:`cloud_agent_host.archive.sandbox_archive_presigned`). This relay joins
the two, and does nothing else:

* it serves one request, ``POST /archive-requests``, to a caller holding the
  sandbox manager's token, which every other caller is refused;
* it forwards a batch of archive operations, no larger than one can be, to the
  control plane's ``/v1/agent/host/archive-requests`` with the host credential,
  read from the runner's credential file at each request, so a host that
  enrolled again is used at once;
* it answers with what the control plane answered, and nothing the caller
  sent travels on but the batch itself.

So a flaw in the sandbox manager can have only archive requests signed, and
only those the control plane would sign for this host anyway: it cannot send
a heartbeat, claim work or read anything else as the host.

It is a service of its own rather than part of the runner: a deployment drains
the runner before the sandbox manager, whose shutdown stores each retained
group's final archive, and this stays up until Compose replaces the stack.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Final

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from cloud_agent_host.archive.sandbox_archive_presigned import (
    ARCHIVE_RELAY_PATH,
    ARCHIVE_RELAY_PORT,
    MANAGER_TOKEN_HEADER,
    MAX_SIGNED_OPERATIONS,
)
from cloud_agent_host.logging_utils import configure_process_logging, get_logger
from cloud_agent_host.service import enrollment

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

logger = get_logger(__name__)

#: The control plane's route that signs a host's archive requests.
UPSTREAM_PATH: Final = "/v1/agent/host/archive-requests"
#: The largest batch: 128 operations of the longest kind take under 400 KiB.
MAX_REQUEST_BYTES: Final = 1024 * 1024
#: The largest answer: 128 signed requests take under 1 MiB.
MAX_ANSWER_BYTES: Final = 4 * 1024 * 1024
#: The control plane may ask S3 about the bucket's versioning before it signs.
_UPSTREAM_TIMEOUT: Final = httpx.Timeout(60.0, connect=5.0)
_ACTIONS: Final = frozenset(
    {
        "head_object",
        "get_object",
        "put_object",
        "create_multipart_upload",
        "upload_part",
        "complete_multipart_upload",
        "abort_multipart_upload",
        "delete_object",
    }
)
_NO_STORE: Final = {"Cache-Control": "no-store"}


def create_app(
    *,
    control_plane_url: str | None = None,
    manager_token: str | None = None,
    load_credential: Callable[[], str] = enrollment.load_credential,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """The relay, configured from the environment the runner's own settings come from."""
    base_url = (
        control_plane_url
        if control_plane_url is not None
        else os.environ.get("AGENT_CONTROL_PLANE_URL", "")
    ).rstrip("/")
    token = (
        manager_token
        if manager_token is not None
        else os.environ.get("AGENT_SANDBOX_MANAGER_TOKEN", "")
    )
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("AGENT_CONTROL_PLANE_URL must name the control plane")
    if not token:
        raise ValueError("AGENT_SANDBOX_MANAGER_TOKEN must be set")
    upstream_url = f"{base_url}{UPSTREAM_PATH}"
    expected = token.encode()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx.AsyncClient(
            transport=transport, timeout=_UPSTREAM_TIMEOUT, follow_redirects=False
        ) as client:
            app.state.upstream = client
            yield

    # No schema or docs routes: nothing reads them, and they would be served
    # to callers without the token.
    app = FastAPI(
        title="Archive request relay",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.post(ARCHIVE_RELAY_PATH)
    async def relay(request: Request) -> Response:
        presented = request.headers.get(MANAGER_TOKEN_HEADER, "")
        # Bytes, not str: compare_digest raises TypeError for a non-ASCII str.
        if not secrets.compare_digest(expected, presented.encode()):
            return _error(401, "unauthorized", "the sandbox manager's token is required")
        batch = await _batch(request)
        if isinstance(batch, Response):
            return batch
        # Off the event loop: it may read the credential file.
        credential = await asyncio.to_thread(load_credential)
        if not credential:
            logger.warning(
                "archive request relayed before the host enrolled",
                extra={"event": "archive_relay_not_enrolled"},
            )
            return _error(503, "host_not_enrolled", "this host has no credential yet")
        return await _forward(request.app.state.upstream, upstream_url, credential, batch)

    return app


async def _batch(request: Request) -> bytes | Response:
    """The batch as it is forwarded: archive operations, re-encoded once checked."""
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_REQUEST_BYTES:
            return _error(413, "archive_request_too_large", "the batch is larger than any")
    try:
        batch = json.loads(body)
    except ValueError:
        return _error(400, "archive_request_malformed", "the batch is not JSON")
    if not _is_batch(batch):
        return _error(400, "archive_request_malformed", "the body is not a batch of operations")
    return json.dumps(batch, separators=(",", ":")).encode()


def _is_batch(batch: Any) -> bool:
    """A bucket and one to 128 archive operations; the control plane checks each fully."""
    if not isinstance(batch, dict) or set(batch) != {"bucket", "operations"}:
        return False
    operations = batch["operations"]
    return (
        isinstance(batch["bucket"], str)
        and isinstance(operations, list)
        and 1 <= len(operations) <= MAX_SIGNED_OPERATIONS
        and all(
            isinstance(operation, dict)
            and operation.get("action") in _ACTIONS
            and isinstance(operation.get("key"), str)
            for operation in operations
        )
    )


async def _forward(client: httpx.AsyncClient, url: str, credential: str, batch: bytes) -> Response:
    """Send the batch as the host, and answer with the control plane's answer."""
    try:
        async with client.stream(
            "POST",
            url,
            content=batch,
            headers={"Authorization": f"Bearer {credential}", "Content-Type": "application/json"},
        ) as upstream:
            answer = bytearray()
            async for chunk in upstream.aiter_bytes():
                answer.extend(chunk)
                if len(answer) > MAX_ANSWER_BYTES:
                    return _error(502, "control_plane_answer_too_large", "the answer is too large")
            status = upstream.status_code
    except httpx.HTTPError as exc:
        logger.warning(
            "archive request relay could not reach the control plane",
            extra={"event": "archive_relay_unreachable", "error_type": type(exc).__name__},
        )
        return _error(502, "control_plane_unreachable", "the control plane did not answer")
    if status >= 500 or status in (401, 403):
        logger.warning(
            "control plane refused a relayed archive request",
            extra={"event": "archive_relay_refused", "status": status},
        )
    return Response(
        content=bytes(answer), status_code=status, media_type="application/json", headers=_NO_STORE
    )


def _error(status: int, error_type: str, message: str) -> JSONResponse:
    """The control plane's error envelope, so the sandbox manager reads both alike."""
    return JSONResponse(
        {"detail": {"error": {"type": error_type, "message": message}}},
        status_code=status,
        headers=_NO_STORE,
    )


def main(argv: list[str] | None = None) -> int:
    """Serve the relay on the host stack's private network."""
    configure_process_logging()
    parser = argparse.ArgumentParser(
        description="Relay the sandbox manager's archive requests to the control plane."
    )
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=ARCHIVE_RELAY_PORT)
    args = parser.parse_args(argv)
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info", proxy_headers=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["MAX_ANSWER_BYTES", "MAX_REQUEST_BYTES", "UPSTREAM_PATH", "create_app", "main"]

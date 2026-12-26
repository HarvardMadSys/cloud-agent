"""Disposable pre-task subscription sign-in routes on the internal sandbox manager."""

from __future__ import annotations

import base64
import binascii
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Query
from fastapi.responses import StreamingResponse

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api.context import supervisor_error, terminal_error_detail
from cloud_agent_host.manager_api.models import (  # noqa: TC001 — FastAPI resolves request models.
    EphemeralSignInCreateRequest,
    TerminalInputRequest,
)
from cloud_agent_host.manager_api.routing import route
from cloud_agent_host.manager_api.terminals import (
    TERMINAL_STREAM_WAIT_S,
    _terminal_attached_frame,
    _terminal_sse_frame,
)
from cloud_agent_shared.kept_logins import encode_login

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent_host.manager_api.context import ManagerContext


class SubscriptionSignInRoutes:
    """Create, stream, feed, harvest and tear down disposable pre-task sign-in containers."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @route("POST", "/subscription-sign-ins")
    async def create_sign_in(self, body: EphemeralSignInCreateRequest) -> dict[str, Any]:
        """Start one disposable CLI sign-in container for a kept-login agent."""
        context = self._context
        try:
            return await context.endpoint_calls.run_on(
                context.owner_pool,
                lambda: context.ephemeral_sign_ins.create(
                    runtime_id=body.runtime_id,
                    runtime_version=body.runtime_version,
                    rows=body.rows,
                    cols=body.cols,
                ),
            )
        except (SandboxError, ValueError) as exc:
            raise supervisor_error(exc, safe_detail=terminal_error_detail(exc)) from exc

    @route("GET", "/subscription-sign-ins/{session_id}/stream")
    async def stream_sign_in(
        self,
        session_id: str,
        after: int = Query(0, ge=0),
    ) -> StreamingResponse:
        """Stream one disposable sign-in terminal's output as server-sent events."""
        context = self._context
        session = await context.endpoint_calls.run(context.ephemeral_sign_ins.get, session_id)
        session.open_stream()

        async def event_stream() -> AsyncIterator[str]:
            cursor = after
            try:
                yield _terminal_attached_frame(session.descriptor()["last_seq"])
                while True:
                    events = await session.events_after_async(cursor, wait_s=TERMINAL_STREAM_WAIT_S)
                    for event in events:
                        cursor = event.seq
                        yield _terminal_sse_frame(event)
                    descriptor = session.descriptor()
                    if descriptor["state"] != "running" and cursor >= descriptor["last_seq"]:
                        return
                    if not events:
                        yield ": keepalive\n\n"
            finally:
                session.close_stream()

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @route("POST", "/subscription-sign-ins/{session_id}/input")
    async def sign_in_input(self, session_id: str, body: TerminalInputRequest) -> dict[str, Any]:
        """Write one base64-encoded input chunk to a running disposable sign-in PTY."""
        context = self._context
        try:
            data = base64.b64decode(body.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail="terminal input is not valid base64"
            ) from exc
        if len(data) > int(context.settings.applied["terminal_input_max_kib"]) * 1024:
            raise HTTPException(status_code=413, detail="terminal input is too large")
        return await context.endpoint_calls.run_on(
            context.owner_pool,
            lambda: context.ephemeral_sign_ins.write(session_id, data),
        )

    @route("POST", "/subscription-sign-ins/{session_id}/harvest")
    async def harvest_sign_in(self, session_id: str) -> dict[str, Any]:
        """Read the completed login file once CLI exits 0, then destroy the container."""
        context = self._context
        try:
            copy = await context.endpoint_calls.run_on(
                context.owner_pool,
                context.ephemeral_sign_ins.harvest,
                session_id,
            )
        except (SandboxError, ValueError) as exc:
            raise supervisor_error(exc, safe_detail=terminal_error_detail(exc)) from exc
        if copy is None:
            return {"changed": False}
        return {"changed": True, "content": encode_login(copy.data), "digest": copy.digest}

    @route("DELETE", "/subscription-sign-ins/{session_id}")
    async def delete_sign_in(self, session_id: str) -> dict[str, Any]:
        """Cancel and remove one disposable sign-in container."""
        context = self._context
        return await context.endpoint_calls.run_on(
            context.owner_pool,
            context.ephemeral_sign_ins.delete,
            session_id,
        )

"""Disposable pre-task subscription sign-in routes on the internal sandbox manager."""

from __future__ import annotations

import base64
import binascii
from typing import TYPE_CHECKING, Annotated

from fastapi import Query
from fastapi.responses import StreamingResponse

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api.context import supervisor_error, terminal_error_detail
from cloud_agent_host.manager_api.routing import serves, streams
from cloud_agent_host.manager_api.terminals import (
    TERMINAL_STREAM_WAIT_S,
    _terminal_attached_frame,
    _terminal_sse_frame,
)
from cloud_agent_host.refused_call import Refused
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    FOLLOW_SIGN_IN,
    HARVEST_SIGN_IN,
    START_SIGN_IN,
    TYPE_INTO_SIGN_IN,
    ClosedSignIn,
    EphemeralSignInCreateRequest,
    HarvestedSignIn,
    StartedSignIn,
    TerminalFollowRequest,
    TerminalInputRequest,
    TerminalState,
)
from cloud_agent_shared.contract.manager_workspaces import MALFORMED, TOO_LARGE
from cloud_agent_shared.kept_logins import encode_login

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent_host.manager_api.context import ManagerContext


class SubscriptionSignInRoutes:
    """Create, stream, feed, harvest and tear down disposable pre-task sign-in containers."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @serves(START_SIGN_IN)
    async def create_sign_in(self, body: EphemeralSignInCreateRequest) -> StartedSignIn:
        """Start one disposable CLI sign-in container for a kept-login agent."""
        context = self._context
        try:
            started = await context.endpoint_calls.run_on(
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
        return StartedSignIn.model_construct(**started)

    @streams(FOLLOW_SIGN_IN)
    async def stream_sign_in(
        self, session_id: str, query: Annotated[TerminalFollowRequest, Query()]
    ) -> StreamingResponse:
        """Stream one disposable sign-in terminal's output as server-sent events."""
        context = self._context
        session = await context.endpoint_calls.run(context.ephemeral_sign_ins.get, session_id)
        session.open_stream()

        async def event_stream() -> AsyncIterator[str]:
            cursor = query.after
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

    @serves(TYPE_INTO_SIGN_IN)
    async def sign_in_input(self, session_id: str, body: TerminalInputRequest) -> TerminalState:
        """Write one base64-encoded input chunk to a running disposable sign-in PTY."""
        context = self._context
        try:
            data = base64.b64decode(body.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise Refused(MALFORMED, "terminal input is not valid base64") from exc
        if len(data) > int(context.settings.applied["terminal_input_max_kib"]) * 1024:
            raise Refused(TOO_LARGE, "terminal input is too large")
        return TerminalState.model_construct(
            **await context.endpoint_calls.run_on(
                context.owner_pool,
                lambda: context.ephemeral_sign_ins.write(session_id, data),
            )
        )

    @serves(HARVEST_SIGN_IN)
    async def harvest_sign_in(self, session_id: str) -> HarvestedSignIn:
        """Read the completed login file once the CLI has exited with 0."""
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
            return HarvestedSignIn.model_construct(changed=False)
        return HarvestedSignIn.model_construct(
            changed=True, content=encode_login(copy.data), digest=copy.digest
        )

    @serves(CANCEL_SIGN_IN)
    async def delete_sign_in(self, session_id: str) -> ClosedSignIn:
        """Cancel and remove one disposable sign-in container."""
        context = self._context
        return ClosedSignIn.model_construct(
            **await context.endpoint_calls.run_on(
                context.owner_pool,
                context.ephemeral_sign_ins.delete,
                session_id,
            )
        )

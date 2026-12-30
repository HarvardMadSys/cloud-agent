"""A workspace's interactive terminals: opening, streaming, keystrokes and suspension."""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import time
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import HTTPException, Query
from fastapi.responses import StreamingResponse

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api.context import (
    ProfilingContext,
    StartSeq,
    supervisor_error,
    terminal_error_detail,
)
from cloud_agent_host.manager_api.operation_call import open_call
from cloud_agent_host.manager_api.routing import serves, streams
from cloud_agent_host.refused_call import Refused
from cloud_agent_shared.contract.call import INVALID
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    FOLLOW_TERMINAL,
    LIST_TERMINALS,
    OPEN_TERMINAL,
    READ_TERMINAL_OUTPUT,
    RESIZE_TERMINAL,
    RESUME_TERMINALS,
    SUSPEND_TERMINALS,
    TYPE_INTO_TERMINAL,
    OpenedTerminal,
    TerminalCoordinationRequest,
    TerminalCreateRequest,
    TerminalFollowRequest,
    TerminalInputRequest,
    TerminalList,
    TerminalOutput,
    TerminalResizeRequest,
    TerminalsResumed,
    TerminalsSuspended,
    TerminalState,
)
from cloud_agent_shared.contract.manager_workspaces import MALFORMED, TOO_LARGE
from cloud_agent_shared.log_context import LogIds

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from cloud_agent_host.manager_api.context import ManagerContext
    from cloud_agent_host.terminal_session import _TerminalEvent

#: How long a terminal stream waits for output before it writes a keepalive comment. Keep it
#: well under the web client's 45 s idle limit (``STREAM_IDLE_TIMEOUT_MS`` in
#: ``apps/frontend/src/lib/api/streamWatchdog.ts``).
TERMINAL_STREAM_WAIT_S = 15.0


def _terminal_sse_frame(event: _TerminalEvent) -> str:
    """Serialize one terminal event using the control plane's stable SSE contract."""
    if event.kind == "output":
        payload = {
            "seq": event.seq,
            "data": base64.b64encode(event.data).decode("ascii"),
        }
    elif event.kind == "reset":
        payload = {"seq": event.seq, "reason": event.reason}
    else:
        payload = {"seq": event.seq, "exit_code": event.exit_code}
    data = json.dumps(payload, separators=(",", ":"))
    return f"id: {event.seq}\nevent: {event.kind}\ndata: {data}\n\n"


def _terminal_attached_frame(last_seq: int) -> str:
    """Tell a new viewer where the terminal's history ends.

    A fresh screen replaying events up to ``last_seq`` must not answer the terminal queries
    among them, or the answers reach the shell as typed input. Not resumable, so it has no id.
    """
    data = json.dumps({"seq": last_seq}, separators=(",", ":"))
    return f"event: attached\ndata: {data}\n\n"


class TerminalRoutes:
    """The terminals of one group's workspace, addressed through any of its members."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    async def _scope(self, workspace_id: str) -> str:
        """The terminal namespace of the workspace's group, once Docker has shown its container."""
        context = self._context
        return await context.joined_reads.read(
            f"terminals {workspace_id}",
            context.container_pool,
            context.terminal_scope,
            workspace_id,
        )

    @serves(OPEN_TERMINAL)
    async def create_terminal(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        profiling: ProfilingContext,
        body: TerminalCreateRequest,
    ) -> OpenedTerminal:
        """Open one terminal, or run one environment action in it."""
        context = self._context
        endpoint_calls = context.endpoint_calls
        call = open_call(profiling, operations=("terminal.open",))
        owner = await endpoint_calls.run(context.retained_owner, workspace_id)
        terminal_token: str | None = None
        sign_in_ended: Callable[[dict[str, Any]], None] | None = None
        try:
            if body.sign_in is not None and (
                body.environment is not None or body.action_id or body.run_id
            ):
                raise Refused(INVALID, "a sign-in terminal runs no environment and no action")
            if body.environment is not None and body.environment.required:
                # The second of two terminals finds what the first one prepared.
                await context.ordered_step(
                    f"terminal environment {workspace_id}",
                    owner.prepare_environment,
                    workspace_id,
                    body.environment,
                    context.environment_preparation,
                    start_seq=start_seq,
                )
            with call.stage("admission"):
                token, descriptor = await context.owner_request(
                    workspace_id, owner.terminal_opened, workspace_id, start_seq=start_seq
                )
            terminal_token = token
            retained = await endpoint_calls.run(owner.backend, workspace_id)

            def on_terminal_closed(last_activity: float) -> None:
                owner.terminal_closed(
                    workspace_id,
                    token,
                    last_activity_monotonic=last_activity,
                )

            if body.sign_in is not None:
                sign_in_ended = owner.on_sign_in_end(body.sign_in.thread_id)
            with call.stage("pty_spawn"):
                body_out = await context.owner_request(
                    workspace_id,
                    context.terminals.create,
                    descriptor.origin_thread_id,
                    rows=body.rows,
                    cols=body.cols,
                    backend=retained,
                    idle_ttl_s=owner.idle_timeout_s,
                    on_closed=on_terminal_closed,
                    environment=body.environment,
                    action_id=body.action_id,
                    run_id=body.run_id,
                    sign_in=body.sign_in,
                    on_sign_in_end=sign_in_ended,
                    # The conversation that opens it: the group's origin can be another one.
                    log_ids=LogIds(thread_id=workspace_id, sandbox_id=descriptor.sandbox_id),
                )
            return OpenedTerminal.model_construct(**call.answer(body_out))
        except Exception as exc:
            # Whatever failed, no terminal is left to end the sign-in or to give the token back:
            # kept, it would hold the group awake until this process ends.
            if sign_in_ended is not None:
                sign_in_ended({})
            if terminal_token is not None:
                with contextlib.suppress(HTTPException, SandboxError):
                    await endpoint_calls.run(owner.terminal_closed, workspace_id, terminal_token)
            if isinstance(exc, (SandboxError, ValueError)):
                secrets = None if body.environment is None else body.environment.secrets()
                detail = terminal_error_detail(exc, secrets_by_name=secrets)
                raise supervisor_error(exc, safe_detail=detail) from exc
            raise

    @serves(READ_TERMINAL_OUTPUT)
    async def terminal_output(self, workspace_id: str, terminal_id: str) -> TerminalOutput:
        """Summarize one terminal's output, or an action's durable result."""
        context = self._context
        scope = await self._scope(workspace_id)

        def read_output() -> dict[str, Any]:
            output = context.terminals.output(scope, terminal_id)
            if output["state"] == "running" and context.retained_owner(workspace_id).workspace_held(
                workspace_id
            ):
                output["state"] = "paused"
            return output

        return TerminalOutput.model_construct(
            **await context.owner_request(workspace_id, read_output)
        )

    @serves(SUSPEND_TERMINALS)
    async def suspend_terminals(
        self, workspace_id: str, body: TerminalCoordinationRequest
    ) -> TerminalsSuspended:
        """Freeze the group's terminals for one protected turn."""
        context = self._context
        scope = await self._scope(workspace_id)
        return TerminalsSuspended.model_construct(
            **await context.ordered_step(
                scope, context.terminals.suspend, scope, job_id=body.job_id
            )
        )

    @serves(RESUME_TERMINALS)
    async def resume_terminals(
        self, workspace_id: str, body: TerminalCoordinationRequest
    ) -> TerminalsResumed:
        """Release one turn's suspension, resuming the terminals after the last."""
        context = self._context
        scope = await self._scope(workspace_id)
        return TerminalsResumed.model_construct(
            **await context.ordered_step(scope, context.terminals.resume, scope, job_id=body.job_id)
        )

    @serves(LIST_TERMINALS)
    async def list_terminals(self, workspace_id: str, profiling: ProfilingContext) -> TerminalList:
        """List the group's open terminals and the limits a new one meets."""
        context = self._context
        terminals = context.terminals
        call = open_call(profiling, operations=("terminal.open",))
        scope = await self._scope(workspace_id)
        with call.stage("list"):
            listed, max_sessions = await context.endpoint_calls.run(
                lambda: (terminals.list(scope), terminals.max_sessions_per_workspace)
            )
            body = {
                "terminals": [TerminalState.model_construct(**terminal) for terminal in listed],
                "max_sessions": max_sessions,
                "max_input_bytes": int(context.settings.applied["terminal_input_max_kib"]) * 1024,
            }
        return TerminalList.model_construct(**call.answer(body))

    @streams(FOLLOW_TERMINAL)
    async def stream_terminal(
        self,
        workspace_id: str,
        terminal_id: str,
        profiling: ProfilingContext,
        query: Annotated[TerminalFollowRequest, Query()],
    ) -> StreamingResponse:
        """Stream one terminal's output after ``query.after`` as server-sent events."""
        context = self._context
        call = open_call(profiling, operations=("terminal.open",))
        scope = await self._scope(workspace_id)
        with call.stage("stream_attach"):
            session = await context.endpoint_calls.run(context.terminals.get, scope, terminal_id)
            session.open_stream()

        async def event_stream() -> AsyncIterator[str]:
            cursor = query.after
            try:
                yield _terminal_attached_frame(session.descriptor()["last_seq"])
                while True:
                    events = await session.events_after_async(
                        cursor,
                        wait_s=TERMINAL_STREAM_WAIT_S,
                    )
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
            headers=call.headers(extra={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}),
        )

    @serves(TYPE_INTO_TERMINAL)
    async def terminal_input(
        self, workspace_id: str, terminal_id: str, body: TerminalInputRequest
    ) -> TerminalState:
        """Write one keystroke chunk to an open terminal."""
        context = self._context
        scope = await context.endpoint_calls.run(context.keystroke_scope, workspace_id)
        try:
            data = base64.b64decode(body.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise Refused(MALFORMED, "terminal input is not valid base64") from exc
        if len(data) > int(context.settings.applied["terminal_input_max_kib"]) * 1024:
            raise Refused(TOO_LARGE, "terminal input is too large")
        session = await context.endpoint_calls.run(
            context.terminals.get_for_control, scope, terminal_id
        )
        return TerminalState.model_construct(
            **await context.owner_request(workspace_id, session.write, data, now=time.monotonic())
        )

    @serves(RESIZE_TERMINAL)
    async def resize_terminal(
        self, workspace_id: str, terminal_id: str, body: TerminalResizeRequest
    ) -> TerminalState:
        """Resize one open terminal's window."""
        context = self._context
        scope = await context.endpoint_calls.run(context.keystroke_scope, workspace_id)
        session = await context.endpoint_calls.run(
            context.terminals.get_for_control, scope, terminal_id
        )
        return TerminalState.model_construct(
            **await context.owner_request(
                workspace_id,
                session.resize,
                rows=body.rows,
                cols=body.cols,
                now=time.monotonic(),
            )
        )

    @serves(CLOSE_TERMINAL)
    async def delete_terminal(self, workspace_id: str, terminal_id: str) -> TerminalState:
        """Close one terminal."""
        context = self._context
        scope = await self._scope(workspace_id)
        held = context.require_shared_supervisor().holding(scope)
        # Places of its own: a terminal can be closed while the chat's other requests wait.
        return TerminalState.model_construct(
            **await context.owner_request(
                f"close {scope}", context.terminals.delete, scope, terminal_id, sandbox_held=held
            )
        )

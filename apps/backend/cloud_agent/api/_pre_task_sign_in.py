"""In-memory routing and SSE relay for disposable pre-task subscription sign-in sessions."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent.api._owner_auth import (
    OWNER_STREAM_MAX_S,
    owner_stream_closes_at,
    owner_stream_guard,
)
from cloud_agent.api._stream_slots import StreamSlots
from cloud_agent.api.errors import typed_error
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping
from cloud_agent_shared.kept_logins import SIGN_IN_SANDBOX_MAX_S

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

    from fastapi import Request

    from cloud_agent.sandbox_manager.sandbox_manager_client import (
        SandboxManagerClient,
        SandboxManagerStream,
    )

#: How long a session's host is remembered: slightly past the life the host gives its sandbox.
_BINDING_TTL_S = SIGN_IN_SANDBOX_MAX_S + 60.0
#: How long a session may count as a slot of its host. The slot is taken before the sandbox starts,
#: and is given back earlier when the sandbox is known to be gone.
SIGN_IN_SLOT_MAX_S = SIGN_IN_SANDBOX_MAX_S + 120.0
#: Maximum concurrent pre-task sign-in sessions per user and process-wide.
_MAX_PER_USER = 2
_MAX_TOTAL = 16
#: SSE frame delimiter written by the sandbox manager.
_SSE_FRAME_END = b"\n\n"
#: Standard SSE response headers.
SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}

SIGN_IN_STREAM_SLOTS = StreamSlots(
    limit=4,
    total=32,
    error_type="too_many_streams",
    message="Too many subscription sign-in streams are open. Close one and try again.",
)


@dataclass(frozen=True)
class SignInBinding:
    """Which host owns one live pre-task subscription sign-in session."""

    session_id: str
    user_id: str
    runtime: str
    sandbox_manager: SandboxManagerClient
    #: The slot it holds on that host.
    slot_id: str
    created_at: float


class PreTaskSignInRegistry:
    """In-memory map of active pre-task sign-in sessions to their host sandbox managers."""

    def __init__(self, *, max_per_user: int = _MAX_PER_USER, max_total: int = _MAX_TOTAL) -> None:
        self._max_per_user = max_per_user
        self._max_total = max_total
        self._bindings: dict[str, SignInBinding] = {}
        self._pending_by_user: dict[str, int] = {}
        self._pending_total = 0

    def _prune(self) -> None:
        cutoff = time.monotonic() - _BINDING_TTL_S
        expired = [sid for sid, item in self._bindings.items() if item.created_at < cutoff]
        for sid in expired:
            self._bindings.pop(sid, None)

    def reserve_check(self, user_id: str) -> None:
        """Refuse a new sign-in when this account or process is already at capacity."""
        self._prune()
        user_count = sum(
            1 for item in self._bindings.values() if item.user_id == user_id
        ) + self._pending_by_user.get(user_id, 0)
        total_count = len(self._bindings) + self._pending_total
        if user_count >= self._max_per_user or total_count >= self._max_total:
            raise typed_error(
                429,
                "too_many_sign_ins",
                "Too many subscription sign-ins are already in progress. Finish or close one first.",
            )

    @contextlib.contextmanager
    def reserve(self, user_id: str) -> Iterator[None]:
        """Hold an in-flight sign-in slot across async host creation until bound or failed."""
        self.reserve_check(user_id)
        self._pending_by_user[user_id] = self._pending_by_user.get(user_id, 0) + 1
        self._pending_total += 1
        try:
            yield
        finally:
            self._pending_total = max(0, self._pending_total - 1)
            remaining = self._pending_by_user.get(user_id, 0) - 1
            if remaining > 0:
                self._pending_by_user[user_id] = remaining
            else:
                self._pending_by_user.pop(user_id, None)

    def put(
        self, *, session_id: str, user_id: str, runtime: str, sandbox_manager: Any, slot_id: str
    ) -> None:
        self._prune()
        self._bindings[session_id] = SignInBinding(
            session_id=session_id,
            user_id=user_id,
            runtime=runtime,
            sandbox_manager=sandbox_manager,
            slot_id=slot_id,
            created_at=time.monotonic(),
        )

    def require(self, *, session_id: str, user_id: str, runtime: str) -> SignInBinding:
        """Return the owner's binding for ``(session_id, runtime)``, or raise 404."""
        self._prune()
        binding = self._bindings.get(session_id)
        if binding is None or binding.user_id != user_id or binding.runtime != runtime:
            raise typed_error(404, "sign_in_not_found", "Subscription sign-in session not found.")
        return binding

    def pop(self, *, session_id: str, user_id: str, runtime: str) -> SignInBinding | None:
        """Remove and return the owner's binding when present."""
        self._prune()
        binding = self._bindings.get(session_id)
        if binding is None or binding.user_id != user_id or binding.runtime != runtime:
            return None
        return self._bindings.pop(session_id, None)

    def clear(self) -> None:
        """Drop every binding and pending reservation (used by tests)."""
        self._bindings.clear()
        self._pending_by_user.clear()
        self._pending_total = 0


PRE_TASK_SIGN_INS = PreTaskSignInRegistry()


def sign_in_stream_guard(request: Request, user_id: str) -> Callable[[], Awaitable[bool]]:
    """Verify the owner's account remains admitted while streaming sign-in output."""
    return owner_stream_guard(request, user_id)


async def relay_sign_in_stream(
    upstream: SandboxManagerStream,
    request: Request,
    still_admitted: Callable[[], Awaitable[bool]],
) -> AsyncIterator[bytes]:
    """Relay a disposable sign-in SSE stream until exit, disconnect, or cap."""
    clock = asyncio.get_running_loop().time
    closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
    tail = b""
    try:
        chunks = aiter(upstream)
        while True:
            between_frames = tail in {b"", _SSE_FRAME_END}
            async with STOP_NOTICE.ends_wait() if between_frames else contextlib.nullcontext():
                chunk = await anext(chunks, None)
            if chunk is None or await request.is_disconnected():
                break
            yield chunk
            tail = (tail + chunk)[-len(_SSE_FRAME_END) :]
            if tail == _SSE_FRAME_END and (clock() >= closes_at or not await still_admitted()):
                break
    except ProcessStopping:
        return
    finally:
        await upstream.aclose()

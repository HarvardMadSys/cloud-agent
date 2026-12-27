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


@dataclass
class SignInBinding:
    """Which host owns one live pre-task subscription sign-in session."""

    session_id: str
    user_id: str
    runtime: str
    sandbox_manager: SandboxManagerClient
    #: The slot it holds on that host.
    slot_id: str
    created_at: float
    #: When a page last followed it, on the monotonic clock: when it started, until one did.
    followed_at: float
    #: How many pages read its output now.
    followers: int = 0
    #: How many requests store its login now.
    completing: int = 0
    #: Whether it gives way to another sign-in of its owner, which counts in its place meanwhile.
    replaced: bool = False
    #: Whether its page is done with it, and only its sandbox is left to remove.
    over: bool = False

    @contextlib.contextmanager
    def followed(self) -> Iterator[None]:
        """Count one page that reads the output, for as long as the block runs."""
        self.followers += 1
        try:
            yield
        finally:
            self.followers -= 1
            self.followed_at = time.monotonic()

    @contextlib.contextmanager
    def stores_login(self) -> Iterator[None]:
        """Keep the sign-in from giving way while its finished login is stored."""
        self.completing += 1
        try:
            yield
        finally:
            self.completing -= 1


@dataclass(frozen=True)
class _Ended:
    """A sign-in whose page may still ask for it: stored, or replaced by a later one."""

    user_id: str
    runtime: str
    kept: bool
    at: float


class PreTaskSignInRegistry:
    """In-memory map of active pre-task sign-in sessions to their host sandbox managers."""

    def __init__(self, *, max_per_user: int = _MAX_PER_USER, max_total: int = _MAX_TOTAL) -> None:
        self._max_per_user = max_per_user
        self._max_total = max_total
        self._bindings: dict[str, SignInBinding] = {}
        self._ended: dict[str, _Ended] = {}
        self._pending_by_user: dict[str, int] = {}
        self._pending_total = 0

    def _prune(self) -> None:
        cutoff = time.monotonic() - _BINDING_TTL_S
        expired = [sid for sid, item in self._bindings.items() if item.created_at < cutoff]
        for sid in expired:
            self._bindings.pop(sid, None)
        for sid in [sid for sid, item in self._ended.items() if item.at < cutoff]:
            self._ended.pop(sid, None)

    def _at_own_limit(self, user_id: str) -> bool:
        mine = sum(
            1 for item in self._bindings.values() if item.user_id == user_id and not item.replaced
        )
        return mine + self._pending_by_user.get(user_id, 0) >= self._max_per_user

    def _at_total_limit(self) -> bool:
        running = sum(1 for item in self._bindings.values() if not item.replaced)
        return running + self._pending_total >= self._max_total

    def make_room(self, user_id: str) -> SignInBinding | None:
        """At a limit, one of the owner's sign-ins for another to replace (:meth:`replacing`).

        A page that was reloaded or closed leaves a sign-in that nobody can finish or cancel. So
        the one that has gone unread the longest goes first, and one that a page still reads only
        at the owner's own limit, when a page reads each of them: then the oldest.
        """
        self._prune()
        at_own_limit = self._at_own_limit(user_id)
        if not (at_own_limit or self._at_total_limit()):
            return None
        mine = [
            b
            for b in self._bindings.values()
            if b.user_id == user_id
            and not (b.completing or b.replaced)
            and (at_own_limit or not b.followers)
        ]

        return min(
            mine,
            key=lambda b: (True, b.created_at) if b.followers else (False, b.followed_at),
            default=None,
        )

    @contextlib.contextmanager
    def replacing(self, binding: SignInBinding) -> Iterator[None]:
        """Let a new sign-in count in the place of ``binding``, while the block removes its sandbox.

        One whose sandbox is still there afterwards counts again. The next new sign-in then
        prefers another one.
        """
        binding.replaced = True
        try:
            yield
        finally:
            if binding.session_id in self._bindings:
                binding.replaced = False
                binding.followed_at = time.monotonic()

    def finish(self, binding: SignInBinding, *, kept: bool) -> None:
        """End a completed sign-in, and remember one that is ``kept`` for a repeated request."""
        binding.over = True
        if kept:
            self._remember(binding, kept=True)

    def removed(self, binding: SignInBinding) -> None:
        """Forget a sign-in whose sandbox is gone. Until then it counts, or until it expires."""
        if self._bindings.pop(binding.session_id, None) is not None and not binding.over:
            self._remember(binding, kept=False)

    def _remember(self, binding: SignInBinding, *, kept: bool) -> None:
        self._ended[binding.session_id] = _Ended(
            user_id=binding.user_id, runtime=binding.runtime, kept=kept, at=time.monotonic()
        )

    def was_kept(self, *, session_id: str, user_id: str, runtime: str) -> bool:
        """Whether the owner's sign-in was stored already: the answer that said so may be lost."""
        ended = self._ended.get(session_id)
        return ended is not None and (ended.user_id, ended.runtime, ended.kept) == (
            user_id,
            runtime,
            True,
        )

    def reserve_check(self, user_id: str) -> None:
        """Refuse a new sign-in when this account or process is already at capacity."""
        self._prune()
        if self._at_own_limit(user_id):
            message = (
                "Too many subscription sign-ins are already in progress. Finish or close one first."
            )
        elif self._at_total_limit():
            message = "Too many people are signing in right now. Try again in a few minutes."
        else:
            return
        raise typed_error(429, "too_many_sign_ins", message)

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
        now = time.monotonic()
        self._bindings[session_id] = SignInBinding(
            session_id=session_id,
            user_id=user_id,
            runtime=runtime,
            sandbox_manager=sandbox_manager,
            slot_id=slot_id,
            created_at=now,
            followed_at=now,
        )

    def require(self, *, session_id: str, user_id: str, runtime: str) -> SignInBinding:
        """Return the owner's binding for ``(session_id, runtime)``, or raise 404.

        One that gave way to another sign-in raises 410, which its page tells the owner. While its
        sandbox is not gone yet it raises 503, and the page asks again: a sandbox that could not be
        removed goes on, with a login that may be finished.
        """
        binding = self._owned(session_id=session_id, user_id=user_id, runtime=runtime)
        if binding is not None and not binding.over:
            if not binding.replaced:
                return binding
            raise typed_error(
                503,
                "sign_in_being_replaced",
                "This sign-in is ending because you started another one. Try again in a moment.",
            )
        ended = self._ended.get(session_id)
        if ended and not ended.kept and (ended.user_id, ended.runtime) == (user_id, runtime):
            raise typed_error(
                410,
                "sign_in_replaced",
                "This sign-in ended because you started another one. Finish that one, or "
                "try again here.",
            )
        raise typed_error(404, "sign_in_not_found", "Subscription sign-in session not found.")

    def cancel(self, *, session_id: str, user_id: str, runtime: str) -> SignInBinding | None:
        """End the owner's sign-in, when there is one: the caller removes its sandbox."""
        binding = self._owned(session_id=session_id, user_id=user_id, runtime=runtime)
        if binding is not None:
            binding.over = True
        return binding

    def _owned(self, *, session_id: str, user_id: str, runtime: str) -> SignInBinding | None:
        self._prune()
        binding = self._bindings.get(session_id)
        if binding is None or (binding.user_id, binding.runtime) != (user_id, runtime):
            return None
        return binding

    def clear(self) -> None:
        """Drop every binding and pending reservation (used by tests)."""
        self._bindings.clear()
        self._ended.clear()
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
    binding: SignInBinding,
) -> AsyncIterator[bytes]:
    """Relay a disposable sign-in SSE stream until exit, disconnect, or cap.

    A sign-in that gave way to another ends its CLI. That exit is not relayed: the page asks
    again, and is told why.
    """
    clock = asyncio.get_running_loop().time
    closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
    tail = b""
    try:
        chunks = aiter(upstream)
        with binding.followed():
            while True:
                between_frames = tail in {b"", _SSE_FRAME_END}
                async with STOP_NOTICE.ends_wait() if between_frames else contextlib.nullcontext():
                    chunk = await anext(chunks, None)
                if chunk is None or binding.replaced or await request.is_disconnected():
                    break
                yield chunk
                tail = (tail + chunk)[-len(_SSE_FRAME_END) :]
                if tail == _SSE_FRAME_END and (clock() >= closes_at or not await still_admitted()):
                    break
    except ProcessStopping:
        return
    finally:
        await upstream.aclose()

"""Answer a database the control plane cannot reach as an outage, not as a bug.

Every other failure, such as a constraint violation, a statement timeout or a
refused password, is re-raised and stays a 500. Once a response is under way it
cannot become a 503: an event stream is ended cleanly, since its client resumes
from a cursor, and any other response is re-raised, or half a body would read as
a whole one. A model's answer has no cursor to resume from, so the model relay has
its event streams re-raised too (``resumable_streams=False``).

A plain ASGI middleware, because an exception handler is chosen by class, and
these classes (``OSError``, asyncpg's ``InterfaceError``) also carry real bugs.
"""

from __future__ import annotations

import errno
import re
import socket
import traceback
from typing import TYPE_CHECKING

import asyncpg

from cloud_agent.api.errors import error_response
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.responses import Response
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: The catch-all's logger, where the deployment's log selection reads request failures.
logger = get_logger("cloud_agent.app")

#: A restart is over in about a second; a few more keep the retry out of the same window.
RETRY_AFTER_SECONDS = 5

#: SQLSTATEs with which the server ends or refuses a session: shutdown, another
#: backend's crash, not accepting connections, idle timeout, no slot left.
_SESSION_REFUSED = frozenset({"57P01", "57P02", "57P03", "57P05", "53300"})

#: The SQLSTATE of a write on a server that takes none: a standby during a failover, or one set to
#: read-only. A write inside one of this service's own read-only transactions, which would be a
#: bug, has the same state; the warning's traceback names it.
_READ_ONLY = "25006"

#: The one class 08 state that can be the client's own malformed message.
_PROTOCOL_VIOLATION = "08P01"

#: A server error on an idle connection leaves asyncpg's protocol in state 2, and
#: the next statement fails like this before it is sent.
_ENDED_WHILE_IDLE = re.compile(
    r"cannot switch to state \d+; another operation \(2\) is in progress"
)

#: How a refused, reset, timed-out or unresolvable connect arrives. A missing
#: certificate file or a TLS failure is configuration, and not among them.
_NETWORK_ERRORS = (ConnectionError, TimeoutError, socket.gaierror)

#: The errnos of a plain ``OSError`` for an unreachable host or network. Any other
#: (out of descriptors, memory or local ports) is this side's fault and stays a 500.
_UNREACHABLE = frozenset({errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN, errno.ENETDOWN})

#: Where asyncpg opens connections. Only an ``OSError`` raised through one of them
#: can be the database out of reach; an acquire or statement timeout is not.
_CONNECT = ("asyncpg.connection", "connect")
_CONNECTING = "asyncpg.connect_utils"


def database_unavailable(exc: BaseException) -> bool:
    """Whether ``exc``, or an error it was explicitly raised from, is an outage of the database."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if _out_of_reach(current):
            return True
        current = current.__cause__
    return False


def _out_of_reach(exc: BaseException) -> bool:
    if isinstance(exc, asyncpg.PostgresError):
        state = exc.sqlstate or ""
        return (state.startswith("08") and state != _PROTOCOL_VIOLATION) or (
            state in _SESSION_REFUSED or state == _READ_ONLY
        )
    if isinstance(exc, asyncpg.InterfaceError):
        # Not "released back to the pool": that is a caller's bug, and stays a 500.
        return str(exc).endswith("connection is closed")
    if isinstance(exc, asyncpg.InternalClientError):
        return _ENDED_WHILE_IDLE.fullmatch(str(exc)) is not None
    if isinstance(exc, OSError):
        return _while_connecting(exc) and (
            isinstance(exc, _NETWORK_ERRORS) or (type(exc) is OSError and exc.errno in _UNREACHABLE)
        )
    return False


def _while_connecting(exc: BaseException) -> bool:
    for frame, _ in traceback.walk_tb(exc.__traceback__):
        module = frame.f_globals.get("__name__")
        if module == _CONNECTING or (module, frame.f_code.co_name) == _CONNECT:
            return True
    return False


def _event_stream(start: Message) -> bool:
    return any(
        name.lower() == b"content-type" and value.startswith(b"text/event-stream")
        for name, value in start.get("headers", ())
    )


def database_unavailable_response(scope: Scope) -> Response:
    """The main and MCP listeners' 503, in the envelope their refusals use."""
    return error_response(
        503,
        "database_unavailable",
        "The service is briefly unavailable. Please try again shortly.",
        **{"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


class DatabaseUnavailableGuard:
    """Answer a request the database failed with 503, and let every other failure through."""

    def __init__(
        self,
        app: ASGIApp,
        answer: Callable[[Scope], Response] = database_unavailable_response,
        *,
        resumable_streams: bool = True,
    ) -> None:
        """Wrap ``app``; ``answer`` renders the 503 in the listener's own shape.

        ``resumable_streams`` is whether a client can resume the listener's event streams: one
        that cannot would take a clean end for the whole answer.
        """
        self.app = app
        self.answer = answer
        self.resumable_streams = resumable_streams

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on; answer it, or end its event stream, if the database failed it."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = finished = resumable = False

        async def watched(message: Message) -> None:
            nonlocal started, finished, resumable
            if message["type"] == "http.response.start":
                started = True
                resumable = self.resumable_streams and _event_stream(message)
            elif message["type"] == "http.response.body" and not message.get("more_body"):
                finished = True
            await send(message)

        try:
            await self.app(scope, receive, watched)
        except Exception as exc:
            if finished or (started and not resumable):
                raise
            # Judged by its own error alone: Starlette's task group re-raises it ``from``
            # whatever it was handling, so a handler's bug could arrive with an outage as cause.
            if not (_out_of_reach(exc) if started else database_unavailable(exc)):
                raise
            logger.warning(
                "agent_database_unavailable",
                exc_info=exc,
                extra={"event": "agent_database_unavailable", "path": scope.get("path", "")},
            )
            if started:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            else:
                await self.answer(scope)(scope, receive, send)

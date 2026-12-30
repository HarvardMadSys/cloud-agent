"""The ids of the work under way, for the log lines it causes.

Code that starts a piece of work names it once, and a filter on the process's log handler puts
its ids on each line logged meanwhile. The ids are for logs only: nothing is decided by them.
"""

from __future__ import annotations

import functools
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Final, NamedTuple, TypedDict, Unpack, cast

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from starlette.types import ASGIApp, Receive, Scope, Send


class LogIds(TypedDict, total=False):
    """Every id a line can get this way, under the name the log lines use. ``None`` adds nothing."""

    job_id: str | None
    attempt_id: int | None
    thread_id: str | None
    sandbox_id: str | None


_NAMES = tuple(LogIds.__annotations__)
#: The largest id the database gives an attempt.
_LARGEST_ATTEMPT = 2**63 - 1
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: The header that names the work of a request to the sandbox manager.
LOG_CONTEXT_HEADER: Final = "X-Agent-Log-Context"
_LONGEST_HEADER = 512
_NUMBER = re.compile(r"[1-9][0-9]{0,18}")


def well_formed(name: str, value: object) -> bool:
    """Whether ``value`` can be the id ``name``; ``None`` and the name of no id cannot."""
    if name == "attempt_id":
        return type(value) is int and 1 <= value <= _LARGEST_ATTEMPT
    return name in _NAMES and isinstance(value, str) and _ID.fullmatch(value) is not None


class _Held(NamedTuple):
    """The ids of the current task or thread."""

    ids: Mapping[str, object] = {}
    #: Whether a request's task holds them, so that :func:`add` may.
    in_request: bool = False


_NOTHING = _Held()
_held: ContextVar[_Held] = ContextVar("log_context", default=_NOTHING)
#: The ids of a process that serves one turn.
_process: Mapping[str, object] = {}


def _joined(held: Mapping[str, object], given: Mapping[str, object]) -> Mapping[str, object]:
    """``given``, and those of ``held`` that can belong to the same work.

    A given id that differs from the one held names other work. The held ids that are not given
    again are then dropped: a missing id is acceptable, a wrong one is not.
    """
    if any(str(held.get(name, value)) != str(value) for name, value in given.items()):
        return given
    return {**held, **given}


def _allowed(ids: LogIds) -> Mapping[str, object]:
    """Those of ``ids`` that are well formed."""
    return {name: value for name, value in ids.items() if well_formed(name, value)}


@contextmanager
def _during(held: _Held) -> Iterator[None]:
    token = _held.set(held)
    try:
        yield
    finally:
        _held.reset(token)


@contextmanager
def bind(**ids: Unpack[LogIds]) -> Iterator[None]:
    """Give the lines of this block these ids too, and those of the tasks it starts.

    An id that differs from the one held drops the held ids that are not given again. It does so
    in each function here, and where a line names an id itself.

    Always in a ``with`` statement, and never around a ``yield`` outside a context manager: the
    lines of whoever reads the generator would get its ids.
    """
    held = _held.get()
    with _during(held._replace(ids=_joined(held.ids, _allowed(ids)))):
        yield


def add(**ids: Unpack[LogIds]) -> None:
    """Give the rest of this request these ids too, or the rest of a :func:`bind` inside it.

    Only ids that the caller of the request was found to be allowed: any other would put a
    stranger's lines among somebody's. Called in the request's own coroutine or an asynchronous
    dependency, since what a child task or a thread adds does not come back. Outside a request it
    does nothing, because on a pooled thread the ids would stay for the next piece of work.
    """
    held = _held.get()
    if held.in_request:
        _held.set(held._replace(ids=_joined(held.ids, _allowed(ids))))


def carry[**P, T](function: Callable[P, T]) -> Callable[P, T]:
    """``function``, for another thread, logging with the ids held here now.

    For work that ends before its caller returns. It may run many times and at once, which
    ``contextvars.copy_context().run`` refuses. The thread's own ids come back after each run. A
    coroutine function cannot be carried: its body runs after the call.
    """
    held = _held.get()

    @functools.wraps(function)
    def carried(*args: P.args, **kwargs: P.kwargs) -> T:
        with _during(held):
            return function(*args, **kwargs)

    return carried


def bind_process(**ids: Unpack[LogIds]) -> None:
    """Give every line of this process these ids, for a process that serves one turn.

    They reach every thread. May be called again for an id that is known only later. Only the
    turn's own thread calls it, so nothing is locked: a line reads the ids once, and gets those
    from before a call or those from after it.
    """
    global _process
    _process = _joined(_process, _allowed(ids))


def _of_this_work() -> Mapping[str, object]:
    """The process's ids with the context's."""
    return _joined(_process, _held.get().ids)


def request_headers() -> dict[str, str]:
    """The header that gives the sandbox manager the ids held here now; empty without any.

    Made for each request: a client serves many pieces of work, and an id can become known late.
    """
    ids = ";".join(f"{name}={value}" for name, value in _of_this_work().items())
    return {LOG_CONTEXT_HEADER: ids} if ids else {}


def read_header(values: Sequence[str]) -> LogIds:
    """The ids in every :data:`LOG_CONTEXT_HEADER` of one request.

    None at all if there are two headers, or if anything in the one is not as
    :func:`request_headers` writes it. Only for a listener that has checked that its caller is
    one of the service's own processes, since anyone else could name somebody's work.
    """
    if len(values) != 1 or len(values[0]) > _LONGEST_HEADER:
        return {}
    ids: dict[str, object] = {}
    for part in values[0].split(";"):
        name, _, text = part.partition("=")
        value = int(text) if name == "attempt_id" and _NUMBER.fullmatch(text) else text
        if name in ids or not well_formed(name, value):
            return {}
        ids[name] = value
    return cast("LogIds", ids)


def add_to_line(record: logging.LogRecord) -> bool:
    """A log handler's filter: give the line the ids of its work that it does not name itself.

    The ``asyncio`` logger is left out. It reports a lost task when the garbage collector finds
    it, in whichever context that happens.
    """
    if record.name != "asyncio":
        fields = record.__dict__
        own = {name: fields[name] for name in _NAMES if fields.get(name) is not None}
        fields.update(_joined(_of_this_work(), own))
    return True


class RequestLogContext:
    """ASGI middleware that starts each request without ids.

    An application adds it after its other middleware, so that it runs before them. It replaces
    the context because uvicorn starts a pipelined request in that of the request before it. It
    does not restore it, because uvicorn logs an unhandled error after the application has
    returned; the context ends with the request's task.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, in a context of its own."""
        if scope["type"] != "lifespan":
            _held.set(_Held(in_request=True))
        await self.app(scope, receive, send)

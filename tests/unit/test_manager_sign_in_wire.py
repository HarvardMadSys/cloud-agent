"""What the control plane and a host's Sandbox Manager send each other about a sign-in.

One is made in a chat's Terminal, the others in a sandbox that exists for nothing else. Recorded
byte for byte, as ``test_manager_workspace_wire`` does for the requests about a workspace.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.sign_ins import SIGN_IN, SignInManager
from tests.support.workspace_manager import asks

from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.container.sandbox import SandboxError, TerminalNotSupportedError
from cloud_agent_host.session_lifecycle import SessionBusy, SessionInTransition
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    FOLLOW_SIGN_IN,
    HARVEST_SIGN_IN,
    START_SIGN_IN,
    TAKE_NEW_SIGN_IN,
    TYPE_INTO_SIGN_IN,
    EphemeralSignInCreateRequest,
    SharedNewSignInRequest,
    TerminalFollowRequest,
    TerminalInputRequest,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

    type Send = Callable[[SandboxManagerClient], Awaitable[Any]]
    type Arranged = Callable[[SignInManager], Awaitable[None]]

ALL = "/subscription-sign-ins"
ONE = f"{ALL}/{SIGN_IN}"
IN_A_CHAT = "/shared-sandboxes/athr_source/new-sign-in"


def _starts(runtime_id: str = "grok", **asked: Any) -> Send:
    return asks(START_SIGN_IN, EphemeralSignInCreateRequest(runtime_id=runtime_id, **asked))


def _type(data: str) -> Send:
    return asks(TYPE_INTO_SIGN_IN, TerminalInputRequest(data=data), session_id=SIGN_IN)


_start = _starts(rows=30, cols=100)
_harvest = asks(HARVEST_SIGN_IN, session_id=SIGN_IN)
_cancel = asks(CANCEL_SIGN_IN, session_id=SIGN_IN)
_follow = asks(FOLLOW_SIGN_IN, TerminalFollowRequest(after=3), session_id=SIGN_IN)
_take = asks(
    TAKE_NEW_SIGN_IN,
    SharedNewSignInRequest(runtime_id="codex", slot_id=2),
    thread_id="athr_source",
)


async def _started(manager: SignInManager) -> None:
    await _start(manager.wire.client)


async def _signed_in(manager: SignInManager) -> None:
    await _started(manager)
    manager.login_ends()


async def _without_a_login(manager: SignInManager) -> None:
    await _signed_in(manager)
    manager.supervisor.login = manager.runner.login = None


def _shell(**changed: Any) -> str:
    state = {"id": SIGN_IN, "shell": "sh", "state": "running", "cwd": "/workspace"}
    size = {"rows": 30, "cols": 100, "last_seq": 0}
    return json.dumps({**state, **size, **changed}, separators=(",", ":"))


@dataclass(frozen=True)
class Asked:
    """One request of the client, and what each side sends for it."""

    send: Send
    method: str
    path: str
    answer: str
    body: str = ""
    timeout_s: float | None = 60.0
    #: What the host has first.
    arranged: Arranged | None = None


ASKED = {
    "start": Asked(
        _start,
        "POST",
        ALL,
        _shell(runtime_id="grok"),
        body='{"runtime_id":"grok","runtime_version":null,"rows":30,"cols":100}',
    ),
    "start a version": Asked(
        _starts(runtime_version="1.2.3"),
        "POST",
        ALL,
        _shell(rows=24, cols=80, runtime_id="grok"),
        body='{"runtime_id":"grok","runtime_version":"1.2.3","rows":24,"cols":80}',
    ),
    "type": Asked(
        _type("bHM="),
        "POST",
        f"{ONE}/input",
        _shell(),
        body='{"data":"bHM="}',
        timeout_s=15,
        arranged=_started,
    ),
    "harvest": Asked(
        _harvest,
        "POST",
        f"{ONE}/harvest",
        f'{{"changed":true,"content":"dGhlLWxvZ2lu","digest":"{"d" * 64}"}}',
        arranged=_signed_in,
    ),
    "harvest nothing": Asked(
        _harvest, "POST", f"{ONE}/harvest", '{"changed":false}', arranged=_without_a_login
    ),
    "cancel": Asked(
        _cancel, "DELETE", ONE, f'{{"id":"{SIGN_IN}","state":"closed"}}', arranged=_started
    ),
    "take the sign-in of a chat": Asked(
        _take,
        "POST",
        IN_A_CHAT,
        '{"changed":true,"content":"dGhlLWxvZ2lu","signed_in_at":1700000000}',
        body='{"runtime_id":"codex","slot_id":2}',
    ),
    "take none": Asked(
        _take,
        "POST",
        IN_A_CHAT,
        '{"changed":false}',
        body='{"runtime_id":"codex","slot_id":2}',
        arranged=_without_a_login,
    ),
}


@pytest.fixture
def manager(monkeypatch) -> SignInManager:
    return SignInManager(monkeypatch)


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", ASKED.values(), ids=ASKED.keys())
async def test_a_request_and_its_answer(manager, asked):
    if asked.arranged is not None:
        await asked.arranged(manager)
        manager.wire.exchanges.clear()

    returned = await asked.send(manager.wire.client)

    (exchange,) = manager.wire.exchanges
    typed = {"content-type": "application/json"} if asked.body else {}
    assert (exchange.method, exchange.path) == (asked.method, asked.path)
    assert exchange.body.decode() == asked.body
    assert exchange.sent_with == typed
    assert exchange.timeout_s == asked.timeout_s
    assert (exchange.status, exchange.answered_as) == (200, {"content-type": "application/json"})
    assert exchange.answer.decode() == asked.answer
    assert returned.model_dump(exclude_unset=True) == json.loads(exchange.answer)


@pytest.mark.asyncio
async def test_the_terminal_of_a_sign_in_that_is_followed(manager):
    await _signed_in(manager)

    stream = await _follow(manager.wire.client)
    received = b"".join([chunk async for chunk in stream])
    await stream.aclose()

    exchange = manager.wire.last()
    assert (exchange.method, exchange.path) == ("GET", f"{ONE}/stream?after=3")
    assert (exchange.body, exchange.sent_with, exchange.timeout_s) == (b"", {}, None)
    assert received == exchange.answer == b'event: attached\ndata: {"seq":1}\n\n'
    assert exchange.answered_as == {
        "content-type": "text/event-stream; charset=utf-8",
        "cache-control": "no-cache",
        "x-accel-buffering": "no",
    }
    assert (stream.content_length, stream.profiling_answer) == (None, None)


@dataclass(frozen=True)
class Declined:
    """One request that the host refuses, and what the client's caller learns of it."""

    send: Send
    status: int
    sentence: str
    arranged: Arranged | None = None
    #: The code that the answer names, if it is not the one that is usual for its status.
    code: str | None = None
    #: The headers of the answer besides its type and that.
    named: dict[str, str] = field(default_factory=dict)


MISSING = "Sign-in session not found."
UNAVAILABLE = "terminal is unavailable"


READABLE = {"x-sandbox-owner-readable": "1"}
CODES = {
    400: "malformed",
    404: "not_found",
    409: "conflict",
    413: "too_large",
    422: "invalid",
    429: "too_many",
    503: "unavailable",
}


def _failing(failure: Exception) -> Arranged:
    async def arrange(manager: SignInManager) -> None:
        manager.supervisor.failure = manager.runner.failure = failure

    return arrange


async def _full(manager: SignInManager) -> None:
    manager.sign_ins._max_sessions = 0


async def _stopping(manager: SignInManager) -> None:
    manager.sign_ins._stop.set()


async def _without_a_runner(manager: SignInManager) -> None:
    manager.sign_ins._runner = None


DECLINED = {
    "an agent whose sign-in is not kept": Declined(
        _starts("claude-code"),
        422,
        "This agent does not support pre-task kept subscription sign-in.",
    ),
    "a host that starts none": Declined(
        _start, 503, "This host cannot start ephemeral subscription sign-ins.", _without_a_runner
    ),
    "a host that stops": Declined(
        _start, 503, "This host is shutting down and cannot start new sign-ins.", _stopping
    ),
    "a host that is full": Declined(
        _start, 429, "Too many subscription sign-ins are running on this host.", _full
    ),
    "a sandbox that does not start": Declined(
        _start, 503, UNAVAILABLE, _failing(SandboxError("docker said no"))
    ),
    "a sandbox without terminals": Declined(
        _start, 503, UNAVAILABLE, _failing(TerminalNotSupportedError("no terminals here"))
    ),
    "a version that cannot be": Declined(
        _start, 422, UNAVAILABLE, _failing(ValueError("no version"))
    ),
    "follow one that is gone": Declined(_follow, 404, MISSING),
    "type into one that is gone": Declined(_type("bHM="), 404, MISSING),
    "harvest one that is gone": Declined(_harvest, 404, MISSING),
    "cancel one that is gone": Declined(_cancel, 404, MISSING),
    "input that is no base64": Declined(
        _type("***"), 400, "terminal input is not valid base64", _started
    ),
    "input that is too large": Declined(
        _type("YWFh" * 21_900), 413, "terminal input is too large", _started
    ),
    "input after the end": Declined(_type("bHM="), 409, "terminal is not running", _signed_in),
    "harvest too early": Declined(_harvest, 409, "Sign-in has not finished yet.", _started),
    "a chat that is busy": Declined(
        _take, 409, "it is busy", _failing(SessionBusy("it is busy")), "busy", READABLE
    ),
    "a chat that changes": Declined(
        _take,
        409,
        "it is stopping",
        _failing(SessionInTransition("it is stopping")),
        "transition",
        READABLE,
    ),
    "a login that cannot be read": Declined(
        _take, 503, UNAVAILABLE, _failing(SandboxError("docker no"))
    ),
    "a login of another place": Declined(
        _take, 422, UNAVAILABLE, _failing(ValueError("another slot"))
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("declined", DECLINED.values(), ids=DECLINED.keys())
async def test_a_request_that_is_refused(manager, declined):
    if declined.arranged is not None:
        await declined.arranged(manager)

    with pytest.raises(SandboxManagerError) as refused:
        await declined.send(manager.wire.client)

    exchange = manager.wire.last()
    assert (refused.value.status_code, refused.value.message) == (
        declined.status,
        declined.sentence,
    )
    assert exchange.status == declined.status
    assert json.loads(exchange.answer) == {"detail": declined.sentence}
    assert exchange.answered_as == {
        "content-type": "application/json",
        "x-refusal": declined.code or CODES[declined.status],
        **declined.named,
    }

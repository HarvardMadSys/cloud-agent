"""What each caller of a host does when one field of the answer is wrong.

A fault in a field that the caller does not use changes nothing of what it does. One in a field that
it uses is a failure after which nothing is lost: it never reads as "there is nothing".

Every field of every answer is made wrong in turn, and read by the real client.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import HTTPException
from tests.servers.test_environment_action_refusals import _JOB, _Runs, _start
from tests.support.host_calls import TERMINAL_LIMITS, terminal
from tests.unit.test_pre_task_subscription_sign_in import _pool_host

from cloud_agent.api import environments, kept_logins
from cloud_agent.api._pre_task_sign_in import PRE_TASK_SIGN_INS
from cloud_agent.application import (
    chat_terminals,
    kept_logins as chat_logins,
    owner_termination,
    ssh_servers,
)
from cloud_agent.application.chat_workspace import ChatWorkspace
from cloud_agent.application.terminal_coordination import resume_settled_terminal
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_commands import open_terminal, prepare_environment
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_environment import (
    APPLY_SSH_ACCESS,
    PREPARE_ENVIRONMENT,
    READ_PREPARATION,
)
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    CLOSE_TERMINAL,
    HARVEST_SIGN_IN,
    LIST_TERMINALS,
    OPEN_TERMINAL,
    READ_TERMINAL_OUTPUT,
    RESIZE_TERMINAL,
    RESUME_TERMINALS,
    START_SIGN_IN,
    SUSPEND_TERMINALS,
    TAKE_NEW_SIGN_IN,
    TYPE_INTO_SIGN_IN,
    TerminalResizeRequest,
)
from cloud_agent_shared.environment import BoundEnvironment

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from cloud_agent_shared.contract.call import Call

pytestmark = pytest.mark.asyncio

_CHAT, _SESSION = "athr_1", "sgn_1"
_MEASURED = {
    "profiling_call_id": "call",
    "profiling_recorded": True,
    "profiling_operation": "terminal_open",
    "profiling_truncated": False,
    "stages": [],
}
_STEP = {
    "phase": "start",
    "state": "failed",
    "output": "done",
    "duration_seconds": 1.5,
    "exit_code": 0,
    "ran": True,
    "detail": None,
    "snapshot_id": None,
}
_PREPARED = {"binding_id": "bound", "container_id": "c", "boot_id": "b", "steps": [_STEP]}
_ENDED = {"output": "done", "exit_code": 0}

#: What a host answers that is well. Each has every field of the answer's type.
GOOD: dict[Call[Any, Any], dict[str, Any]] = {
    LIST_TERMINALS: {
        "terminals": [terminal(id="term_1"), terminal(id="term_2")],
        **TERMINAL_LIMITS,
        **_MEASURED,
    },
    OPEN_TERMINAL: {**terminal(id="term_run", state="exited"), **_ENDED, **_MEASURED},
    READ_TERMINAL_OUTPUT: {**terminal(id="term_run", state="exited"), **_ENDED},
    CLOSE_TERMINAL: terminal(state="closed"),
    RESIZE_TERMINAL: terminal(),
    SUSPEND_TERMINALS: {"ok": True, "suspended": 2},
    RESUME_TERMINALS: {"ok": True, "resumed": 2},
    START_SIGN_IN: {**terminal(id=_SESSION), "runtime_id": "grok"},
    TYPE_INTO_SIGN_IN: terminal(id=_SESSION),
    CANCEL_SIGN_IN: {"id": _SESSION, "state": "closed"},
    HARVEST_SIGN_IN: {"changed": True, "content": "the login", "digest": "d"},
    TAKE_NEW_SIGN_IN: {"changed": True, "content": "the login", "signed_in_at": 1_700_000_000},
    PREPARE_ENVIRONMENT: _PREPARED,
    READ_PREPARATION: {
        **_PREPARED,
        **{f"{part}_done": True for part in ("setup", "update", "start")},
        "update_pending": False,
        "ready": True,
    },
    APPLY_SSH_ACCESS: {"newest": True, "revision": 3, "running": True},
}


class _Host:
    """A host behind the real client. It answers :data:`GOOD`, but for one field."""

    def __init__(self, call: Call[Any, Any] | None = None, wrong: str = "") -> None:
        self.asked: list[Call[Any, Any]] = []
        #: The last part of the path of each request.
        self.named: list[str] = []
        self._answers = copy.deepcopy(GOOD)
        if call is not None:
            _spoil(self._answers[call], wrong)

    def client(self) -> SandboxManagerClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))
        return SandboxManagerClient("http://host", "token", client=http)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"ok": True})
        (call,) = [
            call
            for call in GOOD
            if call.method == request.method
            and re.fullmatch(re.sub(r"{\w+}", "[^/]+", call.path), request.url.path)
        ]
        self.asked.append(call)
        self.named.append(request.url.path.rpartition("/")[2])
        return httpx.Response(200, json=self._answers[call])

    def closed(self) -> list[str]:
        """The terminals that it was asked to close."""
        asked = zip(self.asked, self.named, strict=True)
        return [name for call, name in asked if call is CLOSE_TERMINAL]


def _spoil(answer: dict[str, Any], path: str) -> None:
    """Give the field at ``path`` a value that no field has."""
    name, _, rest = path.partition(".")
    if rest:
        _spoil(answer[name][0], rest)
    else:
        answer[name] = {"wrong": ["type"]}


def _fields(answer: dict[str, Any], before: str = "") -> Iterator[str]:
    for name, value in answer.items():
        yield before + name
        if isinstance(value, list) and value:
            yield from _fields(value[0], f"{before}{name}.")


# -- the callers ----------------------------------------------------------------------------------
# Each does what the program does and returns all that comes of it.


async def _close_after_lost_access(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(chat_terminals, "registered_host", AsyncMock(return_value=host.client()))
    patched.setattr(chat_terminals, "chat_workspace_id", lambda _job: _CHAT)
    await chat_terminals._close_terminals({}, None)  # type: ignore[typeddict-item]
    return host.closed()


async def _end_an_accounts_access(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    row = {"host": "h", "status": "online", "sandbox_manager_url": "http://host"}
    storage: Any = SimpleNamespace(host_pool=SimpleNamespace(get_host=AsyncMock(return_value=row)))
    patched.setattr(sandbox_manager_routing, "sandbox_manager_for_host", lambda _row: host.client())
    group = {"host": "h", "sandbox_id": "s", "workspace_id": _CHAT}
    ended = await owner_termination._end_group_terminals(storage, group, "token", timedelta())
    return ended, host.closed(), host.asked[-1] is RESUME_TERMINALS


async def _resume_after_a_turn(host: _Host, _patched: pytest.MonkeyPatch) -> Any:
    return await resume_settled_terminal(_CHAT, job_id="ajob_1", sandbox_manager=host.client())


async def _push_ssh_servers(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    chats = ("athr_1", "athr_2")
    groups = [{"sandbox_id": c, "origin_thread_id": c, "host": "h"} for c in chats]
    failed = Mock()
    patched.setattr(ssh_servers.logger, "warning", failed)
    patched.setattr(ssh_servers, "ssh_key_cipher", lambda: None)
    patched.setattr(ssh_servers, "build_ssh_access", lambda *_: {"revision": 3})
    patched.setattr(ssh_servers, "sandbox_manager_for_host", lambda _row: host.client())
    states = {chat: {"sandbox_id": chat} for chat in chats}
    repository = SimpleNamespace(
        running_groups_for_ssh_change=AsyncMock(return_value=groups),
        ssh_group_states=AsyncMock(return_value=states),
    )
    store: Any = SimpleNamespace(
        ssh_servers=repository, host_pool=SimpleNamespace(get_host=AsyncMock(return_value={}))
    )
    await ssh_servers.push_ssh_access(store)
    return len(host.asked), failed.called


class _Logins:
    """The slots of the sign-ins, and the logins that were stored."""

    def __init__(self) -> None:
        self.held: set[str] = set()
        self.tried: list[str] = []
        self.stored: list[Any] = []

    async def hold_sign_in_slot(self, *, slot_id: str, host: str, max_s: float) -> bool:
        self.held.add(slot_id)
        self.tried.append(host)
        return True

    async def release_sign_in_slot(self, *, slot_id: str) -> None:
        self.held.discard(slot_id)


async def _sign_in(
    host: _Host, patched: pytest.MonkeyPatch, step: Callable[..., Awaitable[Any]], *, begun: bool
) -> Any:
    """One request about a sign-in before a task: its answer, the slots, hosts and logins."""
    logins = _Logins()

    async def keep(_store: Any, *, content: str, **_said: Any) -> str:
        logins.stored.append(content)
        return "kept"

    rows = [{**_pool_host(name), "is_active": False} for name in ("host-0", "host-1")]
    store = SimpleNamespace(
        subscription_logins=logins,
        host_pool=SimpleNamespace(runner_pool=AsyncMock(return_value=(rows, None, {}, set()))),
    )
    patched.setattr(kept_logins, "keeps_sign_in", lambda _runtime: True)
    patched.setattr(kept_logins, "keep_new_sign_in", keep)
    patched.setattr(kept_logins, "sandbox_manager_for_host", lambda _row: host.client())
    PRE_TASK_SIGN_INS.clear()
    if begun:
        logins.held.add("slot")
        PRE_TASK_SIGN_INS.put(
            session_id=_SESSION,
            user_id="alice",
            runtime="grok",
            sandbox_manager=host.client(),
            slot_id="slot",
        )
    try:
        answer = await step(user={"user_id": "alice"}, store=store)
        said = getattr(answer, "id", None) or getattr(answer, "kept", None)
    except HTTPException as refused:
        said = refused.status_code
    finally:
        PRE_TASK_SIGN_INS.clear()
    removed = CANCEL_SIGN_IN in host.asked
    return said, len(logins.held), len(logins.tried), logins.stored, removed


async def _start_a_sign_in(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(**given: Any) -> Any:
        body = kept_logins.PreTaskSignInCreateRequest(rows=24, cols=80)
        return await kept_logins.start_pre_task_sign_in("grok", body, **given)

    return await _sign_in(host, patched, step, begun=False)


async def _type_into_a_sign_in(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(user: Any, store: Any) -> Any:
        body = kept_logins.PreTaskSignInInputRequest(data="DQ==")
        return await kept_logins.send_pre_task_sign_in_input("grok", _SESSION, body, user=user)

    return await _sign_in(host, patched, step, begun=True)


async def _finish_a_sign_in(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(**given: Any) -> Any:
        return await kept_logins.complete_pre_task_sign_in("grok", _SESSION, **given)

    return await _sign_in(host, patched, step, begun=True)


async def _cancel_a_sign_in(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(**given: Any) -> Any:
        return await kept_logins.cancel_pre_task_sign_in("grok", _SESSION, **given)

    return await _sign_in(host, patched, step, begun=True)


async def _keep_a_chats_sign_in(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    keep = AsyncMock(return_value="kept")
    patched.setattr(chat_logins, "keeps_sign_in", lambda _runtime: True)
    patched.setattr(chat_logins, "keep_new_sign_in", keep)
    try:
        said: Any = await chat_logins.keep_terminal_sign_in(
            SimpleNamespace(),  # type: ignore[arg-type]
            host.client(),
            user_id="alice",
            job_id="ajob_1",
            thread_id=_CHAT,
            runtime="codex",
            slot_id=2,
        )
    except SandboxManagerError as exc:
        said = exc.status_code
    return said, [(c.kwargs["content"], c.kwargs["signed_in_at"]) for c in keep.await_args_list]


async def _start_an_action(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    runs = _Runs()
    try:
        await _start(patched, runs, broker=host.client())
    except SandboxManagerError:
        return "failed", runs.run["state"]
    return runs.run["state"], runs.run["output"], runs.run["exit_code"], runs.run["terminal_id"]


async def _of_a_run(
    host: _Host, patched: pytest.MonkeyPatch, step: Callable[..., Awaitable[Any]]
) -> Any:
    run = {
        "id": "run",
        "state": "running",
        "terminal_id": "term_run",
        "updated_at": datetime.now(UTC),
    }
    changed: list[Any] = []

    async def update(_user: str, _run: str, change: dict[str, Any]) -> dict[str, Any]:
        changed.append(change)
        return run | change

    repository = SimpleNamespace(
        get_environment_action_run=AsyncMock(return_value=run), update_environment_action_run=update
    )
    patched.setattr(environments, "_action_context", AsyncMock(return_value=(_JOB, host.client())))
    try:
        await step(
            "run",
            user={"user_id": "alice"},
            store=SimpleNamespace(environments=repository),
            credentials=None,
        )
    except SandboxManagerError:
        changed.append("failed")
    return changed, len(host.closed())


async def _look_at_an_action(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    return await _of_a_run(host, patched, environments.action_status)


async def _stop_an_action(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    return await _of_a_run(host, patched, environments.stop_action)


async def _view_an_environment(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    from cloud_agent.api import _owner_auth

    patched.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=_JOB))
    patched.setattr(
        sandbox_manager_routing, "sandbox_manager_for_job", AsyncMock(return_value=host.client())
    )
    repository = SimpleNamespace(
        workspace_environment_view=AsyncMock(
            return_value={"binding_id": "bound", "required": True, "steps": "as stored"}
        ),
        redact_environment_steps=AsyncMock(side_effect=lambda _user, _binding, steps: steps),
    )
    store = SimpleNamespace(environments=repository, conversation_queries=None, host_pool=None)
    view = await environments.workspace_environment("job", {"user_id": "alice"}, store)
    return view["steps"]


async def _skip_a_failed_start(host: _Host, patched: pytest.MonkeyPatch) -> Any:
    from cloud_agent.api import _owner_auth

    job = {"thread_id": _CHAT, "environment_binding_id": "bound"}
    patched.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=job))
    patched.setattr(environments, "_job_entitled", AsyncMock())
    patched.setattr(
        sandbox_manager_routing, "sandbox_manager_for_job", AsyncMock(return_value=host.client())
    )
    skip = AsyncMock()
    store = SimpleNamespace(
        environments=SimpleNamespace(request_skip_environment_start=skip),
        conversation_queries=None,
        host_pool=None,
    )
    try:
        await environments.skip_environment_start("job", {"user_id": "alice"}, store, None)
    except SandboxManagerError as exc:
        return exc.status_code, skip.await_count
    return "skipped", skip.await_count


async def _prepare_an_environment(host: _Host, _patched: pytest.MonkeyPatch) -> Any:
    bound = BoundEnvironment(binding_id="bound", start_script="make serve")
    try:
        return await prepare_environment(host.client(), _CHAT, bound)
    except SandboxManagerError as exc:
        return exc.status_code


async def _open_a_shell(host: _Host, _patched: pytest.MonkeyPatch) -> Any:
    try:
        opened = await open_terminal(host.client(), _CHAT, rows=24, cols=80)
    except SandboxManagerError as exc:
        return exc.status_code
    return {name: value for name, value in opened.items() if name not in _MEASURED}


async def _show_the_terminals(host: _Host, _patched: pytest.MonkeyPatch) -> Any:
    workspace = ChatWorkspace(_CHAT, host.client(), Mock())
    try:
        listed = await workspace.ask(LIST_TERMINALS, NoFields())
    except SandboxManagerError as exc:
        return exc.status_code
    return {name: value for name, value in listed.items() if name not in _MEASURED}


async def _resize_a_terminal(host: _Host, _patched: pytest.MonkeyPatch) -> Any:
    workspace = ChatWorkspace(_CHAT, host.client(), Mock())
    size = TerminalResizeRequest(rows=24, cols=80)
    try:
        return await workspace.ask(RESIZE_TERMINAL, size, terminal_id="term_1")
    except SandboxManagerError as exc:
        return exc.status_code


class Caller(NamedTuple):
    """One caller, and what comes of a wrong value in each field that it uses."""

    does: Callable[[_Host, pytest.MonkeyPatch], Awaitable[Any]]
    call: Call[Any, Any]
    uses: dict[str, Any]


def _each(names: str, outcome: Any) -> dict[str, Any]:
    return dict.fromkeys(names.split(), outcome)


_TERMINAL = "id shell state cwd rows cols last_seq"
_OF_EACH = " ".join(f"terminals.{name}" for name in _TERMINAL.split())
_OF_A_STEP = " ".join(f"steps.{name}" for name in _STEP)
#: Its request, with the slot kept, one host tried, nothing stored and nothing removed.
_NOT_KNOWN = (503, 1, 1, [], False)

CALLERS = [
    Caller(_close_after_lost_access, LIST_TERMINALS, _each("terminals terminals.id", [])),
    Caller(_close_after_lost_access, CLOSE_TERMINAL, {}),
    Caller(
        _end_an_accounts_access,
        LIST_TERMINALS,
        # It is tried again.
        _each("terminals terminals.id", (False, [], False)),
    ),
    *(
        Caller(_end_an_accounts_access, call, {})
        for call in (SUSPEND_TERMINALS, CLOSE_TERMINAL, RESUME_TERMINALS)
    ),
    Caller(_resume_after_a_turn, RESUME_TERMINALS, {}),
    Caller(_push_ssh_servers, APPLY_SSH_ACCESS, {}),
    Caller(_start_a_sign_in, START_SIGN_IN, _each("id state rows cols last_seq", _NOT_KNOWN)),
    Caller(_type_into_a_sign_in, TYPE_INTO_SIGN_IN, {}),
    Caller(_cancel_a_sign_in, CANCEL_SIGN_IN, {}),
    # The sandbox keeps the login, and its page asks again.
    Caller(_finish_a_sign_in, HARVEST_SIGN_IN, _each("changed content", (503, 1, 0, [], False))),
    Caller(_finish_a_sign_in, CANCEL_SIGN_IN, {}),
    Caller(
        _keep_a_chats_sign_in,
        TAKE_NEW_SIGN_IN,
        {
            # The chat keeps the login, and sends it when its next turn ends.
            **_each("changed content", (502, [])),
            "signed_in_at": (True, [("the login", None)]),
        },
    ),
    # A later read of the run settles it.
    Caller(
        _start_an_action,
        OPEN_TERMINAL,
        {
            **_each("state output exit_code", ("succeeded", "done", 0, None)),
            "id": ("succeeded", "done", 0, None),
        },
    ),
    Caller(
        _look_at_an_action, READ_TERMINAL_OUTPUT, _each("state output exit_code", (["failed"], 0))
    ),
    Caller(
        _stop_an_action,
        READ_TERMINAL_OUTPUT,
        _each("state output exit_code", ([{"state": "stopped"}], 1)),
    ),
    Caller(_stop_an_action, CLOSE_TERMINAL, {}),
    Caller(
        _view_an_environment,
        READ_PREPARATION,
        _each(f"binding_id steps {_OF_A_STEP}", "as stored"),
    ),
    Caller(
        _skip_a_failed_start,
        READ_PREPARATION,
        _each("setup_done steps steps.phase steps.state", (502, 0)),
    ),
    Caller(
        _prepare_an_environment,
        PREPARE_ENVIRONMENT,
        _each(f"binding_id container_id boot_id steps {_OF_A_STEP}", 502),
    ),
    # The page shows all of a terminal.
    Caller(_open_a_shell, OPEN_TERMINAL, _each(_TERMINAL, 502)),
    Caller(
        _show_the_terminals,
        LIST_TERMINALS,
        _each(f"terminals {_OF_EACH} max_sessions max_input_bytes", 502),
    ),
    Caller(_resize_a_terminal, RESIZE_TERMINAL, _each(_TERMINAL, 502)),
]


def _named(value: Any) -> str | None:
    if isinstance(value, Caller):
        return f"{value.does.__name__.strip('_')}-{value.call.path.rpartition('/')[2]}"
    return value or "nothing"


async def _outcome(caller: Caller, host: _Host) -> Any:
    with pytest.MonkeyPatch.context() as patched:
        return await caller.does(host, patched)


@pytest.mark.parametrize(
    ("caller", "wrong"),
    [(caller, field) for caller in CALLERS for field in _fields(GOOD[caller.call])],
    ids=_named,
)
async def test_a_wrong_field_stops_only_a_caller_that_uses_it(caller: Caller, wrong: str) -> None:
    host = _Host(caller.call, wrong)
    came = await _outcome(caller, host)
    assert caller.call in host.asked
    if wrong in caller.uses:
        assert came == caller.uses[wrong]
    else:
        assert came == await _outcome(caller, _Host())


async def test_every_field_of_an_answer_is_made_wrong() -> None:
    for call, answer in GOOD.items():
        assert set(answer) == set(call.answer.model_fields), call.path
        call.answer.model_validate_json(json.dumps(answer))
    for caller in CALLERS:
        assert set(caller.uses) <= set(_fields(GOOD[caller.call]))

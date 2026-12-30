"""What each caller of a host does when one field of the answer is wrong.

A fault in a field that the caller does not use changes nothing of what it does. One in a field that
it uses is a failure after which nothing is lost: it never reads as "there is nothing".

Every field of every answer that a caller uses is made wrong in turn, and all the others at once.
The real client reads the answer.

These are all callers of the calls about terminals, sign-ins and environments, but for the stream
of a terminal: its answer is bytes, which the control plane passes on.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from tests.servers.test_environment_action_refusals import _JOB, _Runs, _start
from tests.support.host_calls import TERMINAL_LIMITS, terminal
from tests.support.owners import account_record
from tests.support.wrong_answers import (
    Caller,
    Host,
    assert_only_a_used_field_matters,
    assert_whole,
    each,
    every_wrong_field,
)
from tests.unit.test_pre_task_subscription_sign_in import _pool_host

from cloud_agent.api import environments, kept_logins, worker, workspace
from cloud_agent.api._local_auth import terminal_open_fence
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._pre_task_sign_in import PRE_TASK_SIGN_INS
from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application.accounts import owner_termination
from cloud_agent.application.integrations import ssh_servers
from cloud_agent.application.models import kept_logins as chat_logins
from cloud_agent.application.turns import session_fork
from cloud_agent.application.workspace import chat_terminals
from cloud_agent.application.workspace.chat_workspace import ChatWorkspace
from cloud_agent.application.workspace.terminal_coordination import resume_settled_terminal
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_commands import prepare_environment
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerError,
)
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
    TYPE_INTO_TERMINAL,
)
from cloud_agent_shared.environment import BoundEnvironment

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from tests.support.wrong_answers import Answers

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
GOOD: Answers = {
    LIST_TERMINALS: {
        "terminals": [terminal(id="term_1"), terminal(id="term_2")],
        **TERMINAL_LIMITS,
        **_MEASURED,
    },
    OPEN_TERMINAL: {**terminal(id="term_run", state="exited"), **_ENDED, **_MEASURED},
    READ_TERMINAL_OUTPUT: {**terminal(id="term_run", state="exited"), **_ENDED},
    CLOSE_TERMINAL: terminal(state="closed"),
    TYPE_INTO_TERMINAL: terminal(),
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


def _closed(host: Host) -> list[str]:
    """The terminals that the host was asked to close."""
    asked = zip(host.asked, host.named, strict=True)
    return [name for call, name in asked if call is CLOSE_TERMINAL]


# -- the callers ----------------------------------------------------------------------------------
# Each does what the program does and returns all that comes of it.


async def _close_after_lost_access(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(chat_terminals, "registered_host", AsyncMock(return_value=host.client()))
    patched.setattr(chat_terminals, "chat_workspace_id", lambda _job: _CHAT)
    await chat_terminals._close_terminals({}, None)  # type: ignore[typeddict-item]
    return _closed(host)


async def _end_an_accounts_access(host: Host, patched: pytest.MonkeyPatch) -> Any:
    row = {"host": "h", "status": "online", "sandbox_manager_url": "http://host"}
    storage: Any = SimpleNamespace(host_pool=SimpleNamespace(get_host=AsyncMock(return_value=row)))
    patched.setattr(sandbox_manager_routing, "sandbox_manager_for_host", lambda _row: host.client())
    group = {"host": "h", "sandbox_id": "s", "workspace_id": _CHAT}
    ended = await owner_termination._end_group_terminals(storage, group, "token", timedelta())
    return ended, _closed(host), host.asked[-1] is RESUME_TERMINALS


async def _resume_after_a_turn(host: Host, _patched: pytest.MonkeyPatch) -> Any:
    return await resume_settled_terminal(_CHAT, job_id="ajob_1", sandbox_manager=host.client())


async def _push_ssh_servers(host: Host, patched: pytest.MonkeyPatch) -> Any:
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
    host: Host, patched: pytest.MonkeyPatch, step: Callable[..., Awaitable[Any]], *, begun: bool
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


async def _start_a_sign_in(host: Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(**given: Any) -> Any:
        body = kept_logins.PreTaskSignInCreateRequest(rows=24, cols=80)
        return await kept_logins.start_pre_task_sign_in("grok", body, **given)

    return await _sign_in(host, patched, step, begun=False)


async def _type_into_a_sign_in(host: Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(user: Any, store: Any) -> Any:
        body = kept_logins.PreTaskSignInInputRequest(data="DQ==")
        return await kept_logins.send_pre_task_sign_in_input("grok", _SESSION, body, user=user)

    return await _sign_in(host, patched, step, begun=True)


async def _finish_a_sign_in(host: Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(**given: Any) -> Any:
        return await kept_logins.complete_pre_task_sign_in("grok", _SESSION, **given)

    return await _sign_in(host, patched, step, begun=True)


async def _cancel_a_sign_in(host: Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(**given: Any) -> Any:
        return await kept_logins.cancel_pre_task_sign_in("grok", _SESSION, **given)

    return await _sign_in(host, patched, step, begun=True)


async def _keep_a_chats_sign_in(host: Host, patched: pytest.MonkeyPatch) -> Any:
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


async def _start_an_action(host: Host, patched: pytest.MonkeyPatch) -> Any:
    runs = _Runs()
    try:
        await _start(patched, runs, broker=host.client())
    except SandboxManagerError:
        return "failed", runs.run["state"]
    return runs.run["state"], runs.run["output"], runs.run["exit_code"], runs.run["terminal_id"]


async def _of_a_run(
    host: Host, patched: pytest.MonkeyPatch, step: Callable[..., Awaitable[Any]]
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
    return changed, len(_closed(host))


async def _look_at_an_action(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _of_a_run(host, patched, environments.action_status)


async def _stop_an_action(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _of_a_run(host, patched, environments.stop_action)


async def _view_an_environment(host: Host, patched: pytest.MonkeyPatch) -> Any:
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


async def _skip_a_failed_start(host: Host, patched: pytest.MonkeyPatch) -> Any:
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


async def _prepare_an_environment(host: Host, _patched: pytest.MonkeyPatch) -> Any:
    bound = BoundEnvironment(binding_id="bound", start_script="make serve")
    try:
        return await prepare_environment(host.client(), _CHAT, bound)
    except SandboxManagerError as exc:
        return exc.status_code


async def _prepare_a_fork(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(session_fork, "_coordinate", AsyncMock())
    patched.setattr(session_fork, "_count_start", AsyncMock(return_value=7))
    patched.setattr(session_fork, "_recorded_group", lambda _operation: {})
    patched.setattr(session_fork, "register_group", AsyncMock())
    bound = BoundEnvironment(binding_id="bound", start_script="make serve")
    operation = {"id": "fork", "source_thread_id": _CHAT}
    released = AsyncMock()
    store: Any = SimpleNamespace(
        session_fork=SimpleNamespace(release_session_fork_materialization=released)
    )
    ready = await session_fork._ready_host(store, host.client(), operation, bound, "token")
    return ready["start_seq"], released.await_count


async def _start_a_refused_action(host: Host, patched: pytest.MonkeyPatch) -> Any:
    """The host refuses the terminal, and is asked what became of the run."""
    host.refuses[OPEN_TERMINAL] = (409, {"detail": "workspace terminal limit reached"})
    return await _start_an_action(host, patched)


async def _open_as_access_ends(host: Host, patched: pytest.MonkeyPatch) -> Any:
    accounts = SimpleNamespace(
        get_account=AsyncMock(return_value=None), reopen_termination=AsyncMock()
    )
    store = SimpleNamespace(local_accounts=accounts)
    try:
        async with terminal_open_fence(store, "alice", host.client(), _CHAT) as opened:
            opened["terminal"] = {"id": "term_1"}
    except HTTPException as refused:
        return refused.status_code, _closed(host), accounts.reopen_termination.await_count


async def _of_a_worker(
    host: Host,
    patched: pytest.MonkeyPatch,
    step: Callable[[Any], Awaitable[Any]],
    *,
    leased: bool = True,
) -> Any:
    """One request of a turn's worker: its answer, and what the host was asked."""
    job = {"id": "ajob_1", "thread_id": _CHAT, "state": "running", "thread_sandbox": {}}
    claims = {"job_id": "ajob_1", "attempt_id": 4, "worker_id": "w", "lease_generation": 1}
    patched.setattr(worker, "_worker_claims", lambda *_: claims)
    patched.setattr(worker, "sandbox_manager_for_attempt", AsyncMock(return_value=None))
    patched.setattr(worker, "hydrate_shared_sandbox_manager", AsyncMock(return_value=host.client()))
    store = SimpleNamespace(
        host_pool=None,
        conversation_queries=SimpleNamespace(get_job=AsyncMock(return_value=job)),
        attempt_commands=SimpleNamespace(set_workspace_ready=AsyncMock(return_value=leased)),
        sandbox=SimpleNamespace(fence_terminal_workspace=AsyncMock(return_value=True)),
    )
    try:
        said = await step(store)
    except HTTPException as refused:
        said = refused.status_code
    return said, [call.path.rpartition("/")[2] for call in host.asked]


async def _suspend_for_a_worker(host: Host, patched: pytest.MonkeyPatch) -> Any:
    body = worker.WorkerTerminalSuspendRequest(phase="workspace_preparing")
    return await _of_a_worker(
        host, patched, lambda store: worker.worker_suspend_terminals("ajob_1", body, None, store)
    )


async def _resume_for_a_worker(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _of_a_worker(
        host, patched, lambda store: worker.worker_resume_terminals("ajob_1", None, store)
    )


async def _resume_for_a_worker_that_lost_its_lease(host: Host, patched: pytest.MonkeyPatch) -> Any:
    """The terminals are suspended again."""
    return await _of_a_worker(
        host,
        patched,
        lambda store: worker.worker_resume_terminals("ajob_1", None, store),
        leased=False,
    )


async def _resume_before_a_finish(host: Host, patched: pytest.MonkeyPatch) -> Any:
    async def step(store: Any) -> Any:
        job = await store.conversation_queries.get_job("ajob_1")
        _manager, left = await worker._resume_before_finish(store, job, attempt_id=4)
        return left

    return await _of_a_worker(host, patched, step)


async def _from_the_browser(
    host: Host, patched: pytest.MonkeyPatch, method: str, path: str, body: Any = None
) -> Any:
    """A request of the browser about a chat's terminals, through the route."""
    job = {"id": "ajob_1", "thread_id": _CHAT}
    opened = ChatWorkspace(_CHAT, host.client(), Mock())
    patched.setattr(workspace, "_opened_terminals", AsyncMock(return_value=(job, opened)))
    patched.setattr(workspace, "attached_terminal_host", lambda _route: host.client())
    route = SimpleNamespace(thread_id=_CHAT, team_access_revoked=False, workspace_ready=True)
    account = AsyncMock(return_value=account_record("alice"))
    store = SimpleNamespace(
        sandbox=SimpleNamespace(terminal_control_route=AsyncMock(return_value=route)),
        local_accounts=SimpleNamespace(get_account=account),
    )
    app = FastAPI()
    app.include_router(workspace.router)
    install_domain_errors(app)
    app.dependency_overrides |= {
        require_agent_owner: lambda: {"user_id": "alice"},
        get_storage: lambda: store,
        get_agent_app_credentials: lambda: None,
        workspace.terminal_access: lambda: SimpleNamespace(recheck=AsyncMock()),
    }
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        answer = await client.request(method, f"/v1/agent/jobs/ajob_1/terminals{path}", json=body)
    if answer.status_code != 200:
        return answer.status_code
    return {name: value for name, value in answer.json().items() if name not in _MEASURED}


async def _open_a_shell(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _from_the_browser(host, patched, "POST", "", {"rows": 24, "cols": 80})


async def _show_the_terminals(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _from_the_browser(host, patched, "GET", "")


async def _type_into_a_terminal(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _from_the_browser(host, patched, "POST", "/term_1/input", {"data": "DQ=="})


async def _resize_a_terminal(host: Host, patched: pytest.MonkeyPatch) -> Any:
    size = {"rows": 24, "cols": 80}
    return await _from_the_browser(host, patched, "POST", "/term_1/resize", size)


async def _close_a_terminal(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _from_the_browser(host, patched, "DELETE", "/term_1")


_TERMINAL = "id shell state cwd rows cols last_seq"
_OF_EACH = " ".join(f"terminals.{name}" for name in _TERMINAL.split())
_OF_A_STEP = " ".join(f"steps.{name}" for name in _STEP)
#: Its request, with the slot kept, one host tried, nothing stored and nothing removed.
_NOT_KNOWN = (503, 1, 1, [], False)

CALLERS = [
    Caller(_close_after_lost_access, LIST_TERMINALS, each("terminals terminals.id", [])),
    Caller(_close_after_lost_access, CLOSE_TERMINAL, {}),
    Caller(
        _end_an_accounts_access,
        LIST_TERMINALS,
        # It is tried again.
        each("terminals terminals.id", (False, [], False)),
    ),
    *(
        Caller(_end_an_accounts_access, call, {})
        for call in (SUSPEND_TERMINALS, CLOSE_TERMINAL, RESUME_TERMINALS)
    ),
    Caller(_resume_after_a_turn, RESUME_TERMINALS, {}),
    Caller(_push_ssh_servers, APPLY_SSH_ACCESS, {}),
    Caller(_start_a_sign_in, START_SIGN_IN, each("id state rows cols last_seq", _NOT_KNOWN)),
    Caller(_type_into_a_sign_in, TYPE_INTO_SIGN_IN, {}),
    Caller(_cancel_a_sign_in, CANCEL_SIGN_IN, {}),
    # The sandbox keeps the login, and its page asks again.
    Caller(_finish_a_sign_in, HARVEST_SIGN_IN, each("changed content", (503, 1, 0, [], False))),
    Caller(_finish_a_sign_in, CANCEL_SIGN_IN, {}),
    Caller(
        _keep_a_chats_sign_in,
        TAKE_NEW_SIGN_IN,
        {
            # The chat keeps the login, and sends it when its next turn ends.
            **each("changed content", (502, [])),
            "signed_in_at": (True, [("the login", None)]),
        },
    ),
    # A later read of the run settles it.
    Caller(
        _start_an_action,
        OPEN_TERMINAL,
        {
            **each("state output exit_code", ("succeeded", "done", 0, None)),
            "id": ("succeeded", "done", 0, None),
        },
    ),
    Caller(
        _look_at_an_action, READ_TERMINAL_OUTPUT, each("state output exit_code", (["failed"], 0))
    ),
    Caller(
        _stop_an_action,
        READ_TERMINAL_OUTPUT,
        each("state output exit_code", ([{"state": "stopped"}], 1)),
    ),
    Caller(_stop_an_action, CLOSE_TERMINAL, {}),
    Caller(
        _view_an_environment,
        READ_PREPARATION,
        each(f"binding_id steps {_OF_A_STEP}", "as stored"),
    ),
    Caller(
        _skip_a_failed_start,
        READ_PREPARATION,
        each("setup_done steps steps.phase steps.state", (502, 0)),
    ),
    Caller(
        _prepare_an_environment,
        PREPARE_ENVIRONMENT,
        each(f"binding_id container_id boot_id steps {_OF_A_STEP}", 502),
    ),
    Caller(_prepare_a_fork, PREPARE_ENVIRONMENT, {}),
    # The run stays as it is, with the refusal, and a later read settles it.
    Caller(
        _start_a_refused_action,
        READ_TERMINAL_OUTPUT,
        each("state output exit_code", ("failed", "starting")),
    ),
    Caller(_open_as_access_ends, CLOSE_TERMINAL, {}),
    Caller(_suspend_for_a_worker, SUSPEND_TERMINALS, {}),
    Caller(_resume_for_a_worker, RESUME_TERMINALS, {}),
    Caller(_resume_for_a_worker_that_lost_its_lease, SUSPEND_TERMINALS, {}),
    Caller(_resume_before_a_finish, RESUME_TERMINALS, {}),
    # The page shows all of a terminal.
    Caller(_open_a_shell, OPEN_TERMINAL, each(_TERMINAL, 503)),
    Caller(
        _show_the_terminals,
        LIST_TERMINALS,
        each(f"terminals {_OF_EACH} max_sessions max_input_bytes", 503),
    ),
    Caller(_type_into_a_terminal, TYPE_INTO_TERMINAL, each(_TERMINAL, 503)),
    Caller(_resize_a_terminal, RESIZE_TERMINAL, each(_TERMINAL, 503)),
    Caller(_close_a_terminal, CLOSE_TERMINAL, each(_TERMINAL, 503)),
]


@every_wrong_field(CALLERS, GOOD)
async def test_a_wrong_field_stops_only_a_caller_that_uses_it(caller: Caller, wrong: str) -> None:
    await assert_only_a_used_field_matters(caller, wrong, GOOD)


async def test_every_field_of_an_answer_is_made_wrong() -> None:
    assert_whole(CALLERS, GOOD)


@pytest.mark.parametrize("content", [None, "absent"])
@pytest.mark.parametrize(
    ("caller", "call", "outcome"),
    [
        (_finish_a_sign_in, HARVEST_SIGN_IN, (503, 1, 0, [], False)),
        (_keep_a_chats_sign_in, TAKE_NEW_SIGN_IN, (502, [])),
    ],
    ids=["before a task", "in a chat"],
)
async def test_a_new_sign_in_without_its_login_is_no_missing_one(
    caller: Any, call: Any, outcome: Any, content: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sandbox that still holds the login stays."""
    host = Host(GOOD)
    host.answers[call]["content"] = None
    if content == "absent":
        del host.answers[call]["content"]
    assert await caller(host, monkeypatch) == outcome

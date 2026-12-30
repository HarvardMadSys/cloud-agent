"""Workspace requests fence a stopped group's restore point and wait for a moved one.

The fence is the last step before a request that may start the container. One that cannot, such as
a terminal's input, resize, kill, listing or stream, takes none.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.session_requests import REGISTERED, group_row

from cloud_agent.api.errors import as_http_exception
from cloud_agent.application.workspace import chat_workspace
from cloud_agent.application.workspace.chat_terminals import attached_terminal_host
from cloud_agent.application.workspace.chat_workspace import (
    ChatWorkspace,
    NoWorkspaceHost,
    fence_workspace_start,
    registered_host,
)
from cloud_agent.application.workspace.workspace_repositories import every_repository
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.sandbox_group import TerminalControlRoute
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_sessions import REGISTER_GROUP

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import HTTPException

_REFUSED = (Refused, Unavailable)


def _answer(refused: pytest.ExceptionInfo[Any]) -> HTTPException:
    """What the owner is answered."""
    return as_http_exception(refused.value)


async def _opened(store: Any, job: Any) -> ChatWorkspace:
    return await ChatWorkspace.at_host(job, every_repository(job), store)


class _Sandbox:
    def __init__(self, state: str | None, start_seq: int | None = 27) -> None:
        self.state = state
        self.start_seq = None if state in ("host_revoked", "moved") else start_seq
        self.fenced: list[str] = []

    async def fence_workspace_start(
        self, *, thread_id: str, host: str, generation: int
    ) -> tuple[str, int | None] | None:
        assert (host, generation) == ("runner-a", 3), "where the request goes"
        self.fenced.append(thread_id)
        return None if self.state is None else (self.state, self.start_seq)


def _store(state: str | None) -> Any:
    return SimpleNamespace(sandbox=_Sandbox(state))


#: The job as its request read it, before any fence: one start behind.
_JOB: Any = {
    "id": "ajob_one",
    "user_id": "owner",
    "thread_id": "athr_one",
    "thread_sandbox": group_row(
        "athr_one", sandbox_id="asbx_one", state="stopped", host="runner-a", start_seq=26
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["stopped", None])
async def test_a_request_fences_the_group_before_it_reaches_the_host(state):
    store = _store(state)

    start_seq = await fence_workspace_start(store, _JOB)

    assert store.sandbox.fenced == ["athr_one"]
    # The request carries the fence it took, not the one its job was read at.
    assert start_seq == (None if state is None else 27)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["restoring"])
async def test_a_moved_group_answers_that_a_message_restores_it(state):
    with pytest.raises(_REFUSED) as refused:
        await fence_workspace_start(_store(state), _JOB)

    assert _answer(refused).status_code == 409
    assert _answer(refused).detail["error"]["type"] == "workspace_restoring"


@pytest.mark.asyncio
async def test_a_job_without_a_conversation_fences_nothing():
    store = _store("cold")

    await fence_workspace_start(store, {**_JOB, "thread_id": None})

    assert store.sandbox.fenced == []


@pytest.mark.asyncio
async def test_a_group_another_host_just_took_is_refused_until_it_is_read_again():
    """The request would reach the host it left, and start the container it left there."""
    with pytest.raises(_REFUSED) as refused:
        await fence_workspace_start(_store("moved"), _JOB)

    assert _answer(refused).status_code == 409
    assert _answer(refused).detail["error"]["type"] == "workspace_not_ready"


@pytest.mark.asyncio
async def test_a_group_on_a_removed_host_is_refused():
    with pytest.raises(_REFUSED) as refused:
        await fence_workspace_start(_store("host_revoked"), _JOB)

    assert _answer(refused).status_code == 409
    error = _answer(refused).detail["error"]
    assert error["type"] == "workspace_unavailable"
    assert "server that has been removed" in error["message"]


def _route(**changes: Any) -> TerminalControlRoute:
    values: dict[str, Any] = {
        "thread_id": "athr_one",
        "workspace_ready": True,
        "terminal_resume_pending": False,
        "group_state": "running",
        "host_revoked": False,
        "host": {"host": "runner-a", "sandbox_manager_url": "http://runner-a.test:8092"},
    }
    return TerminalControlRoute(**{**values, **changes})


class _Manager(AnswersCalls):
    """A sandbox manager that records what reaches it, and may refuse the registration."""

    def __init__(self, happened: list[Any], refusal: SandboxManagerError | None = None) -> None:
        self._happened = happened
        self._refusal = refusal

    @answers(REGISTER_GROUP)
    async def registered(self, _asked: Asked) -> dict[str, Any]:
        self._happened.append("registered")
        if self._refusal is not None:
            raise self._refusal
        return REGISTERED

    def with_start_fence(self, count_start: Callable[[], Awaitable[int | None]]) -> Any:
        self._count_start = count_start
        return self

    async def files(self) -> None:
        """A request, which takes its fence as the real client's does."""
        self._happened.append(("names", await self._count_start()))


class _Workspace:
    """A chat's group and the manager of its host, which record in one list what reaches them."""

    def __init__(
        self, monkeypatch, *, refusal: SandboxManagerError | None = None, **changes: Any
    ) -> None:
        self.happened: list[Any] = []
        self.manager = _Manager(self.happened, refusal)
        self.sandbox = self
        self._read = _route(**changes)
        monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: self.manager)

    async def terminal_control_route(self, *, job_id: str, user_id: str) -> TerminalControlRoute:
        assert (job_id, user_id) == ("ajob_one", "owner")
        return self._read

    async def fence_workspace_start(
        self, *, thread_id: str, host: str, generation: int
    ) -> tuple[str, int | None]:
        assert (host, generation) == ("runner-a", 3)
        self.happened.append(("counted", thread_id))
        if self._read.host_revoked:
            return "host_revoked", None
        return str(self._read.group_state), 27


@pytest.mark.asyncio
async def test_a_start_is_counted_by_the_request_that_names_it(monkeypatch):
    """The manager labels a run only with the fences of the requests it admitted.

    So the request takes its own fence and names it. The registration before it starts nothing.
    """
    workspace = _Workspace(monkeypatch, group_state="stopped")

    opened = await _opened(workspace, _JOB)
    assert (opened.id, opened.host) == ("athr_one", workspace.manager)
    assert workspace.happened == ["registered"]

    await workspace.manager.files()
    assert workspace.happened == ["registered", ("counted", "athr_one"), ("names", 27)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "refusal",
    [
        SandboxManagerError(503, "The shared chat supervisor is temporarily unavailable."),
        SandboxManagerError(409, "shared sandbox lifecycle check is in progress"),
    ],
    ids=["unreachable", "busy"],
)
async def test_a_request_its_manager_does_not_take_counts_no_start(monkeypatch, refusal):
    """Nothing started, so the group's checkpoint still covers it and another host can take it."""
    workspace = _Workspace(monkeypatch, group_state="stopped", refusal=refusal)

    with pytest.raises(_REFUSED) as refused:
        await _opened(workspace, _JOB)

    assert _answer(refused).status_code == refusal.status_code
    assert workspace.happened == ["registered"]


@pytest.mark.asyncio
async def test_a_chats_registrations_are_under_way_a_few_at_a_time(monkeypatch):
    """The server holds them while the chat's sandbox starts or stops, each on a connection."""
    workspace = _Workspace(monkeypatch)
    answer = asyncio.Event()

    async def held(asked: Asked) -> dict[str, Any]:
        workspace.happened.append(asked.request.sandbox_id)
        await answer.wait()
        return REGISTERED

    monkeypatch.setattr(workspace.manager, "registered", held)
    another = {**_JOB, "thread_sandbox": {**_JOB["thread_sandbox"], "sandbox_id": "asbx_two"}}
    requests = [
        asyncio.create_task(registered_host(workspace, job)) for job in [_JOB] * 20 + [another]
    ]
    await asyncio.sleep(0.01)
    assert sorted(workspace.happened) == ["asbx_one"] * 4 + ["asbx_two"]

    monkeypatch.setattr(chat_workspace, "REGISTRATION_S", 0.01)
    with pytest.raises(_REFUSED) as refused:
        await registered_host(workspace, _JOB)
    assert _answer(refused).status_code == 503

    answer.set()
    assert await asyncio.gather(*requests) == [workspace.manager] * 21


@pytest.mark.asyncio
async def test_a_request_with_no_manager_to_ask_counts_no_start(monkeypatch):
    workspace = _Workspace(monkeypatch, group_state="stopped", host=None)

    assert await registered_host(workspace, _JOB) is None
    with pytest.raises(NoWorkspaceHost):
        await _opened(workspace, _JOB)
    assert workspace.happened == []


@pytest.mark.asyncio
@pytest.mark.parametrize("prepare", [_opened, registered_host])
@pytest.mark.parametrize("state", ["cold", "restoring"])
async def test_a_group_a_checkpoint_holds_is_refused_before_a_host_hears_of_it(
    monkeypatch, prepare, state
):
    """A manager told of it could register it as new. The job's own state may be older."""
    workspace = _Workspace(monkeypatch, group_state=state)

    with pytest.raises(_REFUSED) as refused:
        await prepare(workspace, _JOB)

    assert _answer(refused).status_code == 409
    assert _answer(refused).detail["error"]["type"] == "workspace_restoring"
    assert workspace.happened == []


@pytest.mark.asyncio
@pytest.mark.parametrize("prepare", [_opened, registered_host])
async def test_a_group_taken_since_the_job_was_read_is_told_to_neither_host(monkeypatch, prepare):
    """The new host would be told the old host's container, and the old one has lost the chat."""
    taken = {"host": "runner-b", "sandbox_manager_url": "http://runner-b.test:8092"}
    workspace = _Workspace(monkeypatch, group_state="running", host=taken)

    with pytest.raises(_REFUSED) as refused:
        await prepare(workspace, _JOB)

    assert _answer(refused).status_code == 409
    assert _answer(refused).detail["error"]["type"] == "workspace_not_ready"
    assert workspace.happened == []


@pytest.mark.asyncio
@pytest.mark.parametrize("prepare", [_opened, registered_host])
async def test_a_group_on_a_removed_host_is_refused_by_the_fence_that_may_hand_it_on(
    monkeypatch, prepare
):
    """The fence counts no start there; it moves a group that a late checkpoint covers."""
    workspace = _Workspace(monkeypatch, group_state="stopped", host_revoked=True)

    with pytest.raises(_REFUSED) as refused:
        await prepare(workspace, _JOB)

    assert _answer(refused).status_code == 409
    assert "server that has been removed" in _answer(refused).detail["error"]["message"]
    assert workspace.happened == [("counted", "athr_one")]


@pytest.mark.parametrize("state", ["running", "stopped"])
def test_a_terminal_control_call_reaches_its_manager_unfenced(monkeypatch, state):
    """Its read names the host, and nothing it sends can start the container."""
    manager = object()
    reached: list[dict[str, Any]] = []

    def client_for(host: dict[str, Any]) -> Any:
        reached.append(host)
        return manager

    monkeypatch.setattr(sandbox_manager_routing, "_client_for", client_for)

    assert attached_terminal_host(_route(group_state=state)) is manager
    assert reached == [_route().host]


@pytest.mark.parametrize(
    "changes",
    [
        {"group_state": None},
        {"group_state": "restoring"},
        {"host_revoked": True},
        {"terminal_resume_pending": True},
        {"host": None},
    ],
)
def test_a_terminal_control_call_the_general_path_answers(monkeypatch, changes):
    """No group, one a checkpoint holds or on a removed host, a pending resume, no host.

    Each keeps the answer the fence or the resume gives it.
    """

    def client_for(_host: dict[str, Any]) -> Any:
        raise AssertionError("routed past the general path")

    monkeypatch.setattr(sandbox_manager_routing, "_client_for", client_for)

    assert attached_terminal_host(_route(**changes)) is None

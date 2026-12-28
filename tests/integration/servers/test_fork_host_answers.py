"""What becomes of a Fork, and of the chat it copies, for each answer of the chat's host.

The routes, the store, the client and the host's supervisor are the real ones. Docker and the CLIs
are stand-ins, and so is the network between the two, which can lose an answer.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Any, override

import httpx
import pytest
import pytest_asyncio
from tests.integration.servers.test_fork_source_release import (
    _EXPIRE_COORDINATOR_SQL,
    _children,
    _claim_body,
    _claimed_next,
    _fork,
    _group,
    _settled_chat,
)
from tests.integration.servers.test_pending_message_queue import api as api
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory

from cloud_agent.application import session_fork
from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.driver_errors import DriverError
from cloud_agent_host.sandbox_manager import create_app

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from tests.integration.servers.test_pending_message_queue import Api

    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Docker(StandInManager):
    """Holds whichever container the control plane recorded for the chat."""

    @override
    def require_existing(
        self, spec: ChatSandboxSpec, *, container_id: str
    ) -> ChatSandboxInspection:
        recorded = replace(self._inspection(spec), container_id=container_id)
        self.items.setdefault(spec.container_name, recorded)
        return super().require_existing(spec, container_id=container_id)


class _Processes(StandInTransportFactory):
    """The resident CLIs; one named in ``broken`` does not start."""

    def __init__(self) -> None:
        super().__init__()
        self.broken: set[str] = set()

    @override
    def open(self, spec, launch, *, deadline=None):
        if launch.thread_id in self.broken:
            raise DriverError("the CLI did not start")
        return super().open(spec, launch, deadline=deadline)


class _ProcessDied(Exception):
    """The control plane stopped while its request waited for the host."""


class _Host(httpx.AsyncBaseTransport):
    """The chat's host, and the network to it."""

    def __init__(self, docker: StandInManager | None = None) -> None:
        self.processes = _Processes()
        self.supervisor = hooked_supervisor(
            docker or _Docker(),  # type: ignore[arg-type]
            transport_factory=self.processes,  # type: ignore[arg-type]
            native_forker=self._native_fork,
        )
        self._app = httpx.ASGITransport(
            app=create_app(
                backend=ProcessBackend(acknowledged_unsafe=True),
                token="secret",
                shared_session_supervisor=self.supervisor,
            )
        )
        #: The Forks its CLI was asked for, by operation.
        self.native_forks: list[str] = []
        self.cli_fails = False
        #: ``answer`` loses the answer to the next Fork, ``wait`` gives up on it while it runs.
        self.lose: str | None = None
        #: The control plane dies when it would lose that answer, so it does nothing about it.
        self.control_plane_dies = False
        #: ``answer`` loses the answer to the next request to end a Fork, ``request`` that request.
        self.lose_end: str | None = None
        #: How it refuses every request to end a Fork.
        self.refuses_to_end: str | None = None
        self.asked_to_end = 0
        #: Runs once a Fork is answered, before its request reads the answer.
        self.before_answer: Callable[[], Awaitable[None]] | None = None
        self.cli_may_finish = threading.Event()
        self.cli_may_finish.set()
        self._cli_started = threading.Event()
        self._unread: list[asyncio.Task[httpx.Response]] = []

    def _native_fork(self, _spec, _source, operation_id: str, _launch, *_turn_nos) -> str:
        self.native_forks.append(operation_id)
        self._cli_started.set()
        assert self.cli_may_finish.wait(timeout=20)
        if self.cli_fails:
            raise DriverError("the CLI could not fork this session")
        return f"native-of-{operation_id}"

    @override
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/fork/end"):
            self.asked_to_end += 1
            if self.refuses_to_end is not None:
                return self._refusal_to_end(request)
        if self.lose_end is not None and request.url.path.endswith("/fork/end"):
            lose_end, self.lose_end = self.lose_end, None
            if lose_end == "answer":
                await self._app.handle_async_request(request)
            raise httpx.ReadTimeout("no answer", request=request)
        lose, is_fork = self.lose, request.url.path.endswith("/fork")
        if lose is None or not is_fork:
            response = await self._app.handle_async_request(request)
            if is_fork and (before_answer := self.before_answer) is not None:
                self.before_answer = None
                await before_answer()
            return response
        self.lose = None
        answer = asyncio.create_task(self._app.handle_async_request(request))
        if lose == "wait":
            self._unread.append(answer)
            assert await asyncio.to_thread(self._cli_started.wait, 20)
        else:
            await answer
        if self.control_plane_dies:
            raise _ProcessDied
        raise httpx.ReadTimeout("no answer", request=request)

    def _refusal_to_end(self, request: httpx.Request) -> httpx.Response:
        if self.refuses_to_end == "timeout":
            raise httpx.ReadTimeout("no answer", request=request)
        status, answer = {
            "older manager": (404, {"detail": "Not Found"}),
            "error": (500, {"detail": "Internal Server Error"}),
            "still forking": (200, {"ended": False}),
        }[str(self.refuses_to_end)]
        return httpx.Response(status, json=answer, request=request)

    async def finish_unread(self) -> None:
        """Let the CLI finish, and the requests whose answers nobody reads."""
        self.cli_may_finish.set()
        await asyncio.gather(*self._unread)


@pytest_asyncio.fixture
async def host(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Host]:
    host = _Host()
    async with httpx.AsyncClient(transport=host) as http:
        monkeypatch.setattr(
            sandbox_manager_routing,
            "_client_for",
            lambda _row: SandboxManagerClient("http://sandbox-manager", "secret", client=http),
        )
        yield host
        await host.finish_unread()


#: What the owner reads once a Fork whose answer was lost is over, and until then.
_ENDED = {"type": "native_fork_failed", "message": session_fork._UNANSWERED}
_GIVEN_UP = {"type": "native_fork_failed", "message": session_fork._GIVEN_UP}


async def _forked(api: Api, job: dict[str, Any], key: str) -> str:
    """The new chat the owner is answered when forking ``job`` under ``key``."""
    response = await api.client.post(
        f"/v1/agent/jobs/{job['id']}/fork",
        json={"workspace": "shared"},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 201, response.text
    return response.json()["thread_id"]


async def _forks(api: Api) -> list[str]:
    rows = await api.pool.fetch("SELECT state FROM agent_session_forks ORDER BY created_at, id")
    return [row["state"] for row in rows]


async def _open_residencies(api: Api) -> int:
    return await api.pool.fetchval(
        "SELECT count(*) FROM agent_thread_sandbox_memberships WHERE residency_status <> 'none'"
    )


async def test_a_second_fork_succeeds_once_the_cli_has_refused_the_first(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    host.cli_fails = True

    refused = await _fork(api, job, "one")

    assert refused == {
        "type": "native_fork_failed",
        "message": "chat could not be forked",
    }
    assert await _fork(api, job, "one") == refused, "a replay reads the recorded failure"
    assert await _open_residencies(api) == 0
    assert await _children(api, job["thread_id"]) == [(True, None)]

    host.cli_fails = False
    child = await _forked(api, job, "two")

    assert await _forks(api) == ["failed", "ready"]
    assert set(host.supervisor.state.members) == {job["thread_id"], child}


async def test_the_source_chat_takes_its_next_message_once_its_fork_has_failed(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    host.cli_fails = True

    await _fork(api, job, "one")

    group = await _group(api, job["thread_id"])
    assert (group["active_operation_count"], group["native_state"]) == (0, "ready")
    assert group["fork_operation_id"] is None and group["idle_deadline"] is not None
    assert await _claimed_next(api, job["thread_id"])


async def test_a_fork_whose_answer_was_lost_is_ended_and_its_chat_goes_on(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    host.lose = "answer"

    lost = await _fork(api, job, "one")

    assert lost == _ENDED
    unseen = host.processes.transports[-1]
    assert unseen.launch.thread_id != job["thread_id"] and not unseen.alive
    assert set(host.supervisor.state.members) == {job["thread_id"]}
    assert await _children(api, job["thread_id"]) == [(True, None)]
    assert await _open_residencies(api) == 0
    assert await _fork(api, job, "one") == lost, "a replay reads the recorded failure"
    child = await _forked(api, job, "two")
    assert await _forks(api) == ["failed", "ready"]
    assert set(host.supervisor.state.members) == {job["thread_id"], child}
    assert await _claimed_next(api, job["thread_id"])


async def test_a_fork_still_being_made_when_it_is_given_up_ends_once_it_is_made(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    host.lose = "wait"
    host.cli_may_finish.clear()

    assert await _fork(api, job, "one") == _GIVEN_UP

    assert (await _fork(api, job, "two"))["type"] == "fork_in_progress"
    assert not await _claimed_next(api, job["thread_id"]), "the host is still forking"
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    assert await _fork(api, job, "one") == _GIVEN_UP
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    await session_fork.end_given_up_forks(api.store)
    assert await _forks(api) == ["preparing"]

    await host.finish_unread()
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    await session_fork.end_given_up_forks(api.store)

    assert await _forks(api) == ["failed"]
    assert set(host.supervisor.state.members) == {job["thread_id"]}
    assert not host.processes.transports[-1].alive
    assert await _fork(api, job, "one") == _ENDED
    assert len(host.native_forks) == 1
    claim = await api.client.post("/v1/agent/worker/claim", json=_claim_body("w"))
    assert claim.json()["thread_id"] == job["thread_id"], "the message sent meanwhile goes on"


@pytest.mark.parametrize("lost", ["answer", "request"])
async def test_a_fork_is_ended_later_when_the_request_to_end_it_was_lost_too(
    api: Api, host: _Host, lost: str
) -> None:
    job = await _settled_chat(api)
    host.lose, host.lose_end = "answer", lost
    assert await _fork(api, job, "one") == _GIVEN_UP
    await session_fork.end_given_up_forks(api.store)
    assert await _forks(api) == ["preparing"], "the lost request may still arrive"

    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    await session_fork.end_given_up_forks(api.store)

    assert await _forks(api) == ["failed"]
    assert set(host.supervisor.state.members) == {job["thread_id"]}
    assert await _claimed_next(api, job["thread_id"])


async def _minutes_pass(api: Api, minutes: int) -> None:
    """Every time of every Fork lies ``minutes`` further back."""
    await api.pool.execute(
        "UPDATE agent_session_forks SET created_at = created_at - make_interval(mins => $1), "
        "updated_at = updated_at - make_interval(mins => $1), "
        "end_due_at = end_due_at - make_interval(mins => $1), "
        "coordinator_lease_expires_at = "
        "    coordinator_lease_expires_at - make_interval(mins => $1)",
        minutes,
    )


@pytest.mark.parametrize("refuses", ["older manager", "error", "timeout", "still forking"])
async def test_a_host_that_never_ends_a_fork_holds_its_chat_for_fifteen_minutes(
    api: Api, host: _Host, refuses: str
) -> None:
    """Asking the host, by the pass or by a repeated request, does not put off the end."""
    job = await _settled_chat(api)
    host.lose, host.refuses_to_end = "answer", refuses
    assert await _fork(api, job, "one") == _GIVEN_UP
    assert not await _claimed_next(api, job["thread_id"])

    for _minute in range(14):
        await _minutes_pass(api, 1)
        await session_fork.end_given_up_forks(api.store)
        assert await _fork(api, job, "one") == _GIVEN_UP
        assert await api.store.session_fork.reap_stalled_session_forks() == []
    assert host.asked_to_end == 15

    await _minutes_pass(api, 1)
    # A repeated request holds the Fork just when it is due.
    assert await _fork(api, job, "one") == _GIVEN_UP
    await session_fork.end_given_up_forks(api.store)
    (failed,) = await api.store.session_fork.reap_stalled_session_forks()

    assert failed["recovery_action"] == "cleanup"
    assert {residency["role"] for residency in failed["cleanup_residencies"]} == {
        "source",
        "target",
    }
    assert await _forks(api) == ["failed"]
    assert await _children(api, job["thread_id"]) == [(True, None)]
    assert await _fork(api, job, "one") == _ENDED
    claim = await api.client.post("/v1/agent/worker/claim", json=_claim_body("w"))
    assert claim.json()["thread_id"] == job["thread_id"], "the message sent meanwhile goes on"


async def test_a_new_fork_reads_why_it_waits_for_one_that_was_given_up(
    api: Api, host: _Host
) -> None:
    """The web app takes a new key once it has read `native_fork_failed`."""
    job = await _settled_chat(api)
    host.lose, host.refuses_to_end = "answer", "error"
    assert await _fork(api, job, "one") == _GIVEN_UP

    assert await _fork(api, job, "two") == {**_GIVEN_UP, "type": "fork_in_progress"}
    assert await _forks(api) == ["preparing"], "the refused request made none"


async def test_a_lost_answer_does_not_end_a_fork_that_another_request_took_over(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request notices the loss only after its claim ran out and a repeat made the child."""
    job = await _settled_chat(api)
    host.lose = "answer"
    made: list[str] = []
    fork = SandboxManagerClient.fork_shared_session

    async def stalled(self: SandboxManagerClient, *args: Any, **kwargs: Any) -> dict[str, Any]:
        monkeypatch.setattr(SandboxManagerClient, "fork_shared_session", fork)
        try:
            return await fork(self, *args, **kwargs)
        finally:
            await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
            made.append(await _forked(api, job, "one"))

    monkeypatch.setattr(SandboxManagerClient, "fork_shared_session", stalled)

    assert (await _fork(api, job, "one"))["type"] == "fork_in_progress"

    assert await _forks(api) == ["ready"]
    assert set(host.supervisor.state.members) == {job["thread_id"], *made}
    assert host.processes.transports[-1].alive


async def test_a_refusal_ends_no_fork_that_an_earlier_request_still_makes(
    api: Api, host: _Host
) -> None:
    """The host answers the repeated request with an error while it works on the first."""
    job = await _settled_chat(api)
    host.lose, host.control_plane_dies = "wait", True
    host.cli_may_finish.clear()
    with pytest.raises(_ProcessDied):
        await _fork(api, job, "one")
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)

    refused = await _fork(api, job, "one")

    assert refused == {
        "type": "workspace_unavailable",
        "message": "native session fork is already running",
    }
    assert await _forks(api) == ["preparing"]
    await host.finish_unread()
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    child = await _forked(api, job, "one")
    assert len(host.native_forks) == 1
    assert set(host.supervisor.state.members) == {job["thread_id"], child}


async def test_a_repeat_that_fails_leaves_no_child_of_the_request_whose_answer_was_lost(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    host.lose, host.control_plane_dies = "answer", True
    with pytest.raises(_ProcessDied):
        await _fork(api, job, "one")
    first_child = host.processes.transports[-1]
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    host.processes.broken = {job["thread_id"]}

    refused = await _fork(api, job, "one")
    host.processes.broken = set()

    assert refused == {"type": "native_fork_failed", "message": "chat could not be forked"}
    assert not first_child.alive
    # The next Fork's child gets the slot the first one had.
    child = await _forked(api, job, "two")
    assert set(host.supervisor.state.members) == {job["thread_id"], child}


async def test_a_request_that_lost_its_fork_to_a_retry_does_not_end_it(
    api: Api, host: _Host
) -> None:
    """It reads the host's error only after its claim ran out and the retry made the child."""
    job = await _settled_chat(api)
    host.cli_fails = True
    made: list[str] = []

    async def retry() -> None:
        host.cli_fails = False
        await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
        made.append(await _forked(api, job, "one"))

    host.before_answer = retry
    stalled = await _fork(api, job, "one")

    assert stalled == {"type": "workspace_unavailable", "message": "chat could not be forked"}
    assert await _forks(api) == ["ready"]
    assert set(host.supervisor.state.members) == {job["thread_id"], *made}
    assert host.processes.transports[-1].alive
    assert await _forked(api, job, "one") == made[0]


@pytest.mark.parametrize("lost", ["answer", "request"])
async def test_a_retry_ends_a_failed_fork_whose_end_was_not_confirmed(
    api: Api, host: _Host, lost: str
) -> None:
    job = await _settled_chat(api)
    host.cli_fails = True
    host.lose_end = lost
    first = await _fork(api, job, "one")
    assert first == {"type": "workspace_unavailable", "message": "chat could not be forked"}
    assert await _forks(api) == ["preparing"]
    before = await _group(api, job["thread_id"])
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)

    ended = await _fork(api, job, "one")

    assert ended == {"type": "native_fork_failed", "message": "chat could not be forked"}
    after = await _group(api, job["thread_id"])
    assert after["start_seq"] == before["start_seq"], "the retry counted a start it never made"
    assert len(host.native_forks) == 1
    assert await _open_residencies(api) == 0
    host.cli_fails = False
    await _forked(api, job, "two")
    assert await _forks(api) == ["failed", "ready"]


async def test_a_credential_refused_once_the_residencies_exist_ends_the_fork(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await _settled_chat(api)

    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        assert await _open_residencies(api) == 2
        raise ModelConnectionUnusable("changed")

    with monkeypatch.context() as changed:
        changed.setattr(session_fork, "connection_residency_credential", refuse)
        refused = await _fork(api, job, "one")

    assert refused["type"] == "native_fork_failed"
    assert await _open_residencies(api) == 0
    assert host.native_forks == []
    await _forked(api, job, "two")
    assert await _forks(api) == ["failed", "ready"]

"""How a sign-in made before a task ends: stored, given way to another, or left by its page."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.unit.test_pre_task_subscription_sign_in import _FakeRunner, _host_app, _pool_host

from cloud_agent import settings
from cloud_agent.api import _pre_task_sign_in, kept_logins
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._pre_task_sign_in import PRE_TASK_SIGN_INS, relay_sign_in_stream
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.subscriptions import enabled_key
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    HARVEST_SIGN_IN,
    START_SIGN_IN,
)

_SIGN_IN = "/v1/agent/subscription-logins/grok/sign-in"


class _Logins:
    def __init__(self) -> None:
        self.stored: list[dict[str, Any]] = []
        self.held: set[str] = set()

    async def keep_owner_login(self, **kwargs: Any) -> str:
        self.stored.append(kwargs)
        return "kept"

    async def hold_sign_in_slot(self, *, slot_id: str, host: str, max_s: float) -> bool:
        self.held.add(slot_id)
        return True

    async def release_sign_in_slot(self, *, slot_id: str) -> None:
        self.held.discard(slot_id)


class _Pool:
    async def runner_pool(self) -> tuple[Any, ...]:
        return [{**_pool_host("host-1"), "is_active": False}], None, {}, set()


class _Host(AnswersCalls):
    """The control plane's client of a real sandbox manager, whose answers can be lost."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.lost_answers = 0
        self.hangs = False
        self.removes = True

    def _call(self, method: str, path: str, **body: Any) -> dict[str, Any]:
        headers = {"X-Agent-Workspace-Token": "secret"}
        answer = self.client.request(
            method, f"/subscription-sign-ins{path}", headers=headers, **body
        )
        if self.lost_answers:
            self.lost_answers -= 1
            raise SandboxManagerError(503, "No answer.", answered=False)
        if answer.is_error:
            raise SandboxManagerError(answer.status_code, answer.json()["detail"])
        return answer.json()

    @answers(START_SIGN_IN)
    async def start(self, asked: Asked) -> dict[str, Any]:
        return self._call("POST", "", json={"runtime_id": asked.request.runtime_id})

    @answers(HARVEST_SIGN_IN)
    async def harvest(self, asked: Asked) -> dict[str, Any]:
        return self._call("POST", f"/{asked.path['session_id']}/harvest")

    @answers(CANCEL_SIGN_IN)
    async def cancel(self, asked: Asked) -> dict[str, Any]:
        if self.hangs:
            await asyncio.Event().wait()
        if not self.removes:
            raise SandboxManagerError(503, "The sandbox could not be removed.")
        return self._call("DELETE", f"/{asked.path['session_id']}")


@pytest.fixture
def deployment(monkeypatch):
    PRE_TASK_SIGN_INS.clear()
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "pre-task-sign-in-ends-settings-key-32")
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    key = "pre-task-sign-in-ends-test-key-over-32-bytes"
    values = {enabled_key("grok"): True, "source_control_encryption_key": key}
    settings.apply_settings(1, settings.encode_changes(values))
    logins, runner = _Logins(), _FakeRunner(wait_for_input=True)
    store = SimpleNamespace(subscription_logins=logins, host_pool=_Pool())
    app = FastAPI()
    app.include_router(kept_logins.router)
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "user-alice"}
    app.dependency_overrides[get_storage] = lambda: store
    with TestClient(_host_app(runner)) as sandboxes, TestClient(app) as client:
        host = _Host(sandboxes)
        monkeypatch.setattr(kept_logins, "sandbox_manager_for_host", lambda _host: host)
        yield SimpleNamespace(client=client, logins=logins, host=host, runner=runner)
    PRE_TASK_SIGN_INS.clear()


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(s=1000.0)
    monkeypatch.setattr(_pre_task_sign_in, "time", SimpleNamespace(monotonic=lambda: now.s))
    return now


def _start(deployment) -> str:
    answer = deployment.client.post(_SIGN_IN, json={})
    assert answer.status_code == 200, answer.text
    return answer.json()["id"]


def _running(deployment) -> list[str]:
    return [session for session, sandbox in deployment.runner.created if not sandbox.cleaned]


def _finished(deployment, session: str) -> None:
    """The owner finishes at the vendor, and the CLI ends."""
    deployment.host._call("POST", f"/{session}/input", json={"data": "DQ=="})
    streamed = {"headers": {"X-Agent-Workspace-Token": "secret"}}
    with deployment.host.client.stream(
        "GET", f"/subscription-sign-ins/{session}/stream", **streamed
    ) as stream:
        assert "event: exit" in "".join(stream.iter_text())


def test_an_owner_whose_page_was_reloaded_can_sign_in_again_and_again(deployment, clock) -> None:
    sessions = []
    for _ in range(5):
        sessions.append(_start(deployment))
        clock.s += 60
    assert _running(deployment) == sessions[-2:]
    assert len(deployment.logins.held) == 2


def test_a_sign_in_whose_page_is_open_outlives_an_abandoned_one(deployment, clock) -> None:
    followed = _start(deployment)
    clock.s += 60
    abandoned = _start(deployment)
    binding = PRE_TASK_SIGN_INS.require(session_id=followed, user_id="user-alice", runtime="grok")
    with binding.followed():
        clock.s += 60
        third = _start(deployment)
        assert _running(deployment) == [followed, third]
        clock.s += 60
    # Its stream dropped for a moment: the one that nobody has read for longer goes.
    fourth = _start(deployment)
    assert _running(deployment) == [followed, fourth]
    assert abandoned not in _running(deployment)


def test_when_pages_follow_both_the_oldest_goes_and_its_page_is_told(deployment, clock) -> None:
    oldest = _start(deployment)
    clock.s += 60
    newer = _start(deployment)
    bindings = [
        PRE_TASK_SIGN_INS.require(session_id=session, user_id="user-alice", runtime="grok")
        for session in (oldest, newer)
    ]
    with bindings[0].followed(), bindings[1].followed():
        third = _start(deployment)
    assert _running(deployment) == [newer, third]
    told = deployment.client.get(f"{_SIGN_IN}/{oldest}/stream")
    assert told.status_code == 410
    assert told.json()["detail"]["error"]["type"] == "sign_in_replaced"
    # Its page then cancels what is gone already.
    assert deployment.client.delete(f"{_SIGN_IN}/{oldest}").status_code == 204


def test_the_page_of_a_replaced_sign_in_does_not_hear_that_its_cli_ended() -> None:
    """It would call the sign-in failed. The stream ends instead, and the page asks why."""

    class _Upstream:
        closed = False

        async def __aiter__(self):
            yield b"event: output\n\n"
            binding.replaced = True
            yield b"event: exit\n\n"

        async def aclose(self) -> None:
            self.closed = True

    async def _never() -> bool:
        return False

    async def _always() -> bool:
        return True

    PRE_TASK_SIGN_INS.clear()
    PRE_TASK_SIGN_INS.put(
        session_id="s", user_id="u", runtime="grok", sandbox_manager=None, slot_id="slot"
    )
    binding = PRE_TASK_SIGN_INS.require(session_id="s", user_id="u", runtime="grok")
    upstream, request = _Upstream(), SimpleNamespace(is_disconnected=_never)

    async def relayed() -> list[bytes]:
        seen = []
        async for chunk in relay_sign_in_stream(upstream, request, _always, binding):  # type: ignore[arg-type]
            assert binding.followers == 1
            seen.append(chunk)
        return seen

    assert asyncio.run(relayed()) == [b"event: output\n\n"]
    assert upstream.closed and binding.followers == 0
    PRE_TASK_SIGN_INS.clear()


def test_a_sign_in_that_is_being_stored_never_gives_way(deployment) -> None:
    sessions = [_start(deployment), _start(deployment)]
    bindings = [
        PRE_TASK_SIGN_INS.require(session_id=session, user_id="user-alice", runtime="grok")
        for session in sessions
    ]
    with bindings[0].stores_login():
        assert PRE_TASK_SIGN_INS.make_room("user-alice") is bindings[1]
        with bindings[1].stores_login():
            assert deployment.client.post(_SIGN_IN, json={}).status_code == 429


def test_a_full_deployment_ends_no_sign_in_that_a_page_reads() -> None:
    registry = _pre_task_sign_in.PreTaskSignInRegistry(max_per_user=2, max_total=2)
    for user in ("alice", "bob"):
        registry.put(
            session_id=user, user_id=user, runtime="grok", sandbox_manager=None, slot_id=user
        )
    alice = registry.require(session_id="alice", user_id="alice", runtime="grok")
    with alice.followed():
        assert registry.make_room("alice") is None
        with pytest.raises(Exception, match="Too many people are signing in right now"):
            registry.reserve_check("alice")
    # Nobody else's is ended for her.
    assert registry.make_room("carol") is None
    assert registry.make_room("alice") is alice


@pytest.mark.parametrize("fault", ["fails", "hangs"])
def test_a_sign_in_whose_sandbox_was_not_removed_still_counts(
    deployment, monkeypatch, clock, fault
) -> None:
    """Else an owner could start one after another, each with a sandbox and a place on a host."""
    monkeypatch.setattr(kept_logins, "_REMOVAL_WAIT_S", 0.05)
    sessions = [_start(deployment), _start(deployment)]
    deployment.host.removes, deployment.host.hangs = fault != "fails", fault == "hangs"
    for _ in range(4):
        clock.s += 1
        assert deployment.client.post(_SIGN_IN, json={}).status_code == 429
    assert _running(deployment) == sessions and len(deployment.logins.held) == 2
    # Neither ended for nothing: its page goes on.
    for session in sessions:
        PRE_TASK_SIGN_INS.require(session_id=session, user_id="user-alice", runtime="grok")
    # So does one that its page cancelled.
    if fault == "fails":
        assert deployment.client.delete(f"{_SIGN_IN}/{sessions[0]}").status_code == 503
        assert deployment.client.post(_SIGN_IN, json={}).status_code == 429
    deployment.host.removes, deployment.host.hangs = True, False
    third = _start(deployment)
    assert third in _running(deployment) and len(_running(deployment)) == 2
    clock.s += _pre_task_sign_in._BINDING_TTL_S + 1
    _start(deployment), _start(deployment)


def test_a_login_finished_while_its_sign_in_gives_way_is_kept_if_that_fails(deployment) -> None:
    """Its page asks again after a 503, and gives up on a 410."""
    session = _start(deployment)
    _finished(deployment, session)
    path = f"{_SIGN_IN}/{session}/complete"
    binding = PRE_TASK_SIGN_INS.require(session_id=session, user_id="user-alice", runtime="grok")
    with PRE_TASK_SIGN_INS.replacing(binding):
        assert deployment.client.post(path).status_code == 503
    # Its sandbox could not be removed.
    assert deployment.client.post(path).json() == {"kept": True}


def test_two_starts_at_once_never_pass_the_limit() -> None:
    registry = _pre_task_sign_in.PreTaskSignInRegistry(max_per_user=2)
    for name in ("first", "second"):
        registry.put(
            session_id=name, user_id="alice", runtime="grok", sandbox_manager=None, slot_id=name
        )
    first = registry.make_room("alice")
    assert first is not None
    with registry.replacing(first), registry.reserve("alice"):
        second = registry.make_room("alice")
        assert second is not None and second is not first
        with registry.replacing(second), registry.reserve("alice"):
            # Each start has the place of one, and a third finds none.
            assert registry.make_room("alice") is None
            with pytest.raises(Exception, match="already in progress"):
                registry.reserve_check("alice")
            registry.removed(second)
    # The second made room, and the first could not be removed.
    with registry.reserve("alice"), pytest.raises(Exception, match="already in progress"):
        registry.reserve_check("alice")


@pytest.mark.parametrize("stores", [True, False], ids=["answer-lost", "not-stored"])
def test_a_finished_sign_in_can_be_completed_again(deployment, monkeypatch, stores) -> None:
    session = _start(deployment)
    _finished(deployment, session)
    path = f"{_SIGN_IN}/{session}/complete"
    if stores:
        deployment.host.lost_answers = 1
        assert deployment.client.post(path).status_code == 503
    else:

        async def fails(*_args: Any, **_kwargs: Any) -> str:
            raise ConnectionError("the database is gone")

        with monkeypatch.context() as broken:
            broken.setattr(kept_logins, "keep_new_sign_in", fails)
            with pytest.raises(ConnectionError):
                deployment.client.post(path)
    assert _running(deployment) == [session] and not deployment.logins.stored
    # Asked again, also after the answer that said so was lost, it is stored once.
    for _ in range(2):
        answer = deployment.client.post(path)
        assert (answer.status_code, answer.json()) == (200, {"kept": True})
    assert len(deployment.logins.stored) == 1
    assert _running(deployment) == [] and deployment.logins.held == set()


def test_of_two_requests_that_complete_a_sign_in_at_once_both_are_told_it_is_kept(
    deployment, monkeypatch
) -> None:
    """The second reads the login after the first stored it and removed the sandbox."""
    session = _start(deployment)
    _finished(deployment, session)
    path = f"{_SIGN_IN}/{session}/complete"
    harvest = deployment.host.harvest
    first: list[Any] = []

    async def overtaken(asked: Asked) -> dict[str, Any]:
        monkeypatch.setattr(deployment.host, "harvest", harvest)
        first.append(await asyncio.to_thread(_complete_elsewhere))
        return await harvest(asked)

    def _complete_elsewhere() -> Any:
        return TestClient(deployment.client.app).post(path)

    monkeypatch.setattr(deployment.host, "harvest", overtaken)
    second = deployment.client.post(path)
    assert [answer.json() for answer in (*first, second)] == [{"kept": True}] * 2
    assert len(deployment.logins.stored) == 1 and deployment.logins.held == set()

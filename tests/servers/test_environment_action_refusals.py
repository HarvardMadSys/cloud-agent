"""An action that could not start has a result, so that its owner can run it again."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from tests.support.host_calls import UNREADABLE, HostOf, terminal
from tests.support.owners import account_record

from cloud_agent.api import _owner_auth, environments
from cloud_agent.application.workspace.chat_workspace import ChatWorkspace
from cloud_agent.application.workspace.workspace_repositories import every_repository
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.environments.environments import EnvironmentAccessRevoked
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.source_control.entitlement import RepoAccessUnavailable
from cloud_agent_shared.contract.manager_terminals import (
    OPEN_TERMINAL,
    READ_TERMINAL_OUTPUT,
)
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentVariable
from cloud_agent_shared.shared_protocol import SANDBOX_MANAGER_REFUSAL

pytestmark = pytest.mark.asyncio

_JOB = {
    "id": "job",
    "thread_id": "thread",
    "environment_binding_id": "bound",
    "thread_sandbox": {"host": "runner-a", "generation": 1},
}
_MOVED = Refused("conflict", "workspace_not_ready", "This workspace has just moved.")
_LIMIT = SandboxManagerError(409, "workspace terminal limit reached")
_GONE = SandboxManagerError(404, "terminal not found")


class _Runs:
    """The runs a store keeps for one key; ``repeated`` when an earlier request made it."""

    def __init__(self, *, repeated: bool = False) -> None:
        self.run: dict[str, Any] = {
            "id": "run",
            "state": "starting",
            "terminal_id": None,
            "binding_id": "bound",
            "output": "",
        }
        self.repeated = repeated
        self.bound = BoundEnvironment(binding_id="bound")

    async def create_environment_action_run(self, *_arguments: str) -> dict[str, Any]:
        return {**self.run, **({} if self.repeated else {"created": True})}

    async def get_environment_binding(self, *_arguments: str) -> BoundEnvironment:
        return self.bound

    async def update_environment_action_run(self, _user, _run_id, change) -> dict[str, Any]:
        self.run |= change
        return dict(self.run)


async def _start(monkeypatch, runs: _Runs, *, broker: Any = None, refused: Any = None) -> Any:
    workspace = ChatWorkspace("thread", broker, every_repository(_JOB))  # type: ignore[arg-type]
    opened = AsyncMock(return_value=workspace, side_effect=refused)
    monkeypatch.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=_JOB))
    monkeypatch.setattr(environments, "open_terminals", opened)
    return await environments.start_action(
        "job",
        "deploy",
        idempotency_key="key",
        user={"user_id": "alice"},
        store=SimpleNamespace(
            environments=runs,
            conversation_queries=object(),
            local_accounts=SimpleNamespace(
                get_account=AsyncMock(return_value=account_record("alice"))
            ),
        ),
        credentials=None,
    )


def _host(refusal: SandboxManagerError, output: Any) -> HostOf:
    said = output if isinstance(output, Exception) else terminal(**output)
    return HostOf(
        {
            OPEN_TERMINAL: AsyncMock(side_effect=refusal),
            READ_TERMINAL_OUTPUT: AsyncMock(side_effect=[said]),
        }
    )


async def test_a_run_that_the_host_refused_has_failed_and_says_why(monkeypatch):
    runs = _Runs()
    result = await _start(monkeypatch, runs, broker=_host(_LIMIT, _GONE))
    assert (result["state"], result["output"]) == ("failed", "workspace terminal limit reached")
    assert runs.run["state"] == "failed"
    assert "created" not in result


@pytest.mark.parametrize(
    ("known", "state"),
    [
        ({"state": "unknown", "exit_code": None, "output": "Unavailable."}, "unknown"),
        ({"state": "running", "output": "so far"}, "running"),
        ({"state": "exited", "exit_code": 0, "output": "done"}, "succeeded"),
    ],
)
async def test_a_refused_run_that_the_host_knows_has_the_hosts_result(monkeypatch, known, state):
    """The launch got as far as its record, or an earlier request's command is running."""
    result = await _start(monkeypatch, _Runs(), broker=_host(_LIMIT, known))
    assert (result["state"], result["output"]) == (state, known["output"])


@pytest.mark.parametrize(
    "broker",
    [
        _host(UNREADABLE, _GONE),
        _host(UNREADABLE, {"state": "unknown", "exit_code": None}),
        _host(SandboxManagerError(503, "no answer", answered=False), _GONE),
        _host(_LIMIT, SandboxManagerError(503, "no answer", answered=False)),
    ],
    ids=[
        "a start that is not known",
        "a start not seen yet",
        "the start",
        "the look at what started",
    ],
)
async def test_a_run_nobody_can_tell_about_is_still_starting(monkeypatch, broker):
    runs = _Runs()
    with pytest.raises(SandboxManagerError):
        await _start(monkeypatch, runs, broker=broker)
    assert runs.run["state"] == "starting"


@pytest.mark.parametrize(
    ("refused", "reason"),
    [
        (Refused("conflict", "workspace_unavailable", "Not ready."), "Not ready."),
        (Unavailable("workspace_unavailable", "Not answering."), "Not answering."),
        (EnvironmentAccessRevoked("You left the team."), "You left the team."),
        (HTTPException(403, "No access."), "No access."),
        (SandboxManagerError(503, "The host is away.", answered=False), "The host is away."),
    ],
)
async def test_a_run_refused_before_the_host_was_asked_has_failed(monkeypatch, refused, reason):
    result = await _start(monkeypatch, _Runs(), refused=refused)
    assert (result["state"], result["output"]) == ("failed", reason)


async def test_a_repeated_request_refused_early_leaves_the_first_ones_run(monkeypatch):
    runs = _Runs(repeated=True)
    with pytest.raises(HTTPException, match="No access"):
        await _start(monkeypatch, runs, refused=HTTPException(403, "No access."))
    assert runs.run["state"] == "starting"


@pytest.mark.parametrize(
    "known", [_GONE, {"state": "unknown", "exit_code": None, "output": "Unavailable."}]
)
async def test_a_refused_repeat_leaves_a_run_the_first_request_may_be_starting(monkeypatch, known):
    """A result written now would have the first request end the command it started."""
    runs = _Runs(repeated=True)
    with pytest.raises(SandboxManagerError, match="terminal limit"):
        await _start(monkeypatch, runs, broker=_host(_LIMIT, known))
    assert runs.run["state"] == "starting"


def _manager(answer: Any) -> SandboxManagerClient:
    """The real client; ``answer`` gives each request but the health check its reply."""
    return SandboxManagerClient(
        "http://host", "token", client=httpx.AsyncClient(transport=httpx.MockTransport(answer))
    )


@pytest.mark.parametrize(
    ("status", "body", "state"),
    [
        (504, {"detail": "upstream timed out"}, "starting"),
        (504, None, "starting"),
        (502, None, "starting"),
        (502, {"detail": "terminal could not be started"}, "failed"),
    ],
)
async def test_a_gateways_answer_does_not_settle_a_run(monkeypatch, status, body, state):
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404, json={"detail": "terminal not found"})
        return httpx.Response(status, json=body) if body else httpx.Response(status, text="<html>")

    runs = _Runs()
    start = _start(monkeypatch, runs, broker=_manager(answer))
    if state == "starting":
        with pytest.raises(SandboxManagerError):
            await start
    else:
        assert (await start)["output"] == "terminal could not be started"
    assert runs.run["state"] == state


async def test_a_run_waits_for_github_to_answer(monkeypatch):
    """Nothing is refused while GitHub cannot be asked, so the same key asks again."""
    runs = _Runs()
    with pytest.raises(RepoAccessUnavailable):
        await _start(monkeypatch, runs, refused=RepoAccessUnavailable("no answer"))
    assert runs.run["state"] == "starting"


@pytest.mark.parametrize("repeated", [False, True])
@pytest.mark.parametrize("stage", ["fence", "health", "connection", "credential"])
async def test_a_run_whose_request_no_host_took_has_failed(monkeypatch, stage, repeated):
    """Unless it is a repeat: the first request may have been sent."""
    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if stage == "health":
            assert request.url.path == "/health"
            raise httpx.ReadTimeout("no answer")
        if stage == "connection":
            raise httpx.ConnectError("refused")
        if stage == "credential":
            return httpx.Response(401, json={"detail": SANDBOX_MANAGER_REFUSAL})
        sent.append(request.url.path)
        return httpx.Response(200, json={})

    runs = _Runs(repeated=repeated)
    if stage == "health":
        runs.bound = BoundEnvironment(
            binding_id="bound", variables=[EnvironmentVariable(name="A", value="b")]
        )
    host = _manager(answer)
    if stage == "fence":
        host = host.with_start_fence(AsyncMock(side_effect=_MOVED))
    start = _start(monkeypatch, runs, broker=host)
    if repeated:
        with pytest.raises((Refused, SandboxManagerError)):
            await start
    else:
        assert (await start)["output"]
    assert runs.run["state"] == ("starting" if repeated else "failed")
    assert sent == []


async def test_a_run_left_starting_is_settled_by_a_later_read(monkeypatch):
    """The host's record as soon as there is one, else ``unknown`` after twenty minutes."""
    begun = datetime.now(UTC)
    run = {"id": "run", "state": "starting", "terminal_id": None, "updated_at": begun}
    repo = SimpleNamespace(
        get_environment_action_run=AsyncMock(return_value=run),
        update_environment_action_run=AsyncMock(side_effect=lambda _u, _r, change: run | change),
    )
    exited = terminal(state="exited", exit_code=0, output="done")
    broker = HostOf({READ_TERMINAL_OUTPUT: AsyncMock(side_effect=[_GONE, exited, _GONE])})
    monkeypatch.setattr(environments, "_action_context", AsyncMock(return_value=(_JOB, broker)))
    states = []
    for age in (0, 0, 1201):
        run["updated_at"] = begun - timedelta(seconds=age)
        read = await environments.action_status(
            "run",
            user={"user_id": "alice"},
            store=SimpleNamespace(environments=repo),
            credentials=None,
        )
        states.append(read["state"])
    assert states == ["starting", "succeeded", "unknown"]

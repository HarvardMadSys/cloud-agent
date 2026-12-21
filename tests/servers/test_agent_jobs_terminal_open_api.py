"""Opening a terminal in one round trip: its create and its stream, in one request.

``POST /jobs/{id}/terminals/open`` answers SSE. Its first event, ``session``,
is exactly the body ``POST /jobs/{id}/terminals`` answers, and the PTY's own
stream follows as ``GET .../terminals/{terminal_id}/stream`` relays it. The
create and the attach both finish before anything is sent, so a refusal or a
failure of either is the ordinary error response those routes answer, and the
route refuses whatever either of them refuses: the owner and their admission,
the repository, the workspace and its readiness, and the team's environment
(AGENTS.md §7 "Team environments"). These cases reuse the route suite's
in-memory store.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient, Response
from starlette.requests import Request

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.support.fake_storage import (
    _OTHER,
    _OWNER,
    _TERM_LIMITS,
    FakeStorage,
)
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _create_job,
    _EndlessTerminalStream,
    _FakeOwners,
    _FiniteTerminalStream,
    _terminal_session_descriptor,
    _TerminalSessionSandboxManager,
    store,
)
from tests.support.owners import account_record

from cloud_agent.api import workspace as agent_workspace
from cloud_agent.api.errors import typed_error
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas import AgentTerminalSessionCreateRequest
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentVariable

if TYPE_CHECKING:
    from fastapi import HTTPException

pytestmark = pytest.mark.asyncio

_SIZE = {"rows": 30, "cols": 100}
# The header a failed open names the terminal it made with, once its create succeeded.
_MADE = "x-agent-terminal-id"


def _use(monkeypatch: pytest.MonkeyPatch, sandbox_manager: Any) -> None:
    """Resolve every job's sandbox manager to the stand-in."""
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)


def _client(store: FakeStorage) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=_build_app(store)), base_url="http://test")


async def _open(client: AsyncClient, job_id: str, body: dict[str, Any] | None = None) -> Response:
    return await client.post(f"/v1/agent/jobs/{job_id}/terminals/open", json=body or _SIZE)


async def test_open_answers_the_create_body_and_then_the_terminals_own_stream(
    store: FakeStorage, monkeypatch
):
    """One request, one authorization, two sandbox manager calls, nothing changed on the wire.

    The ``session`` event's data is byte for byte what a create answers, and
    what follows it is byte for byte what the sandbox manager streamed. The
    workspace is fenced once, where a create and then an attach fenced it twice.
    """
    sandbox_manager = _TerminalSessionSandboxManager()
    _use(monkeypatch, sandbox_manager)
    async with _client(store) as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        created = await client.post(f"/v1/agent/jobs/{job_id}/terminals", json=_SIZE)
        assert created.status_code == 200
        sandbox_manager.calls.clear()
        fenced = len(store.workspace_start_fences)
        opened = await _open(client, job_id)

    assert opened.status_code == 200
    assert opened.headers["content-type"].startswith("text/event-stream")
    for name, value in agent_workspace._SSE_HEADERS.items():
        assert opened.headers[name] == value
    assert not [name for name in opened.headers if name.startswith("x-agent-profiling")]
    assert opened.content == (
        b"event: session\ndata: "
        + created.content
        + b"\n\n"
        + b"".join(sandbox_manager.stream.chunks)
    )
    assert sandbox_manager.calls == [
        ("create", workspace_id, 30, 100),
        ("stream", workspace_id, "term_1", 0),
    ]
    assert sandbox_manager.stream.closed is True
    assert store.workspace_start_fences[fenced:] == [workspace_id]


@pytest.mark.parametrize(
    "refusal",
    [
        SandboxManagerError(503, "The live workspace is temporarily unavailable."),
        SandboxManagerError(404, "shared chat workspace is not materialized"),
        SandboxManagerError(409, "This workspace already has the most terminals it may open."),
    ],
    ids=["unavailable", "not-materialized", "at-the-cap"],
)
async def test_a_failed_create_is_the_error_a_create_answers_and_nothing_streams(
    store: FakeStorage, monkeypatch, refusal: SandboxManagerError
):
    class _CreateFails(_TerminalSessionSandboxManager):
        async def create_terminal(self, workspace_id: str, *, rows: int, cols: int, profiling=None):
            self.calls.append(("create", workspace_id, rows, cols))
            raise refusal

    sandbox_manager = _CreateFails()
    _use(monkeypatch, sandbox_manager)
    async with _client(store) as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        opened = await _open(client, job_id)
        created = await client.post(f"/v1/agent/jobs/{job_id}/terminals", json=_SIZE)

    assert opened.status_code == created.status_code
    assert opened.status_code >= 400
    assert opened.headers["content-type"] == "application/json"
    assert opened.json() == created.json()
    assert _MADE not in opened.headers
    assert sandbox_manager.calls == [("create", workspace_id, 30, 100)] * 2


class _AttachFails(_TerminalSessionSandboxManager):
    """Creates terminals and lists them, but cannot open a stream."""

    def __init__(self) -> None:
        super().__init__()
        self.created: list[dict[str, Any]] = []

    async def create_terminal(self, workspace_id: str, *, rows: int, cols: int, profiling=None):
        terminal = await super().create_terminal(
            workspace_id, rows=rows, cols=cols, profiling=profiling
        )
        self.created.append(terminal)
        return terminal

    async def list_terminals(self, workspace_id: str, *, profiling=None):
        self.calls.append(("list", workspace_id))
        return {"terminals": list(self.created), **_TERM_LIMITS}

    async def stream_terminal(
        self, workspace_id: str, terminal_id: str, *, after: int, profiling=None
    ):
        self.calls.append(("stream", workspace_id, terminal_id, after))
        raise SandboxManagerError(503, "The live workspace is temporarily unavailable.")


async def test_a_failed_attach_is_the_error_an_attach_answers_and_the_terminal_stays_listed(
    store: FakeStorage, monkeypatch
):
    """The one asymmetric case: created, then its stream could not be opened.

    Nothing was sent, so the answer is the attach's own error, not a stream
    that breaks. The terminal is not killed: it is in the listing, as one
    whose attach failed after its create always was, and the answer names
    it, so the client shows that terminal rather than guess which.
    """
    sandbox_manager = _AttachFails()
    _use(monkeypatch, sandbox_manager)
    async with _client(store) as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        opened = await _open(client, job_id)
        attached = await client.get(f"/v1/agent/jobs/{job_id}/terminals/term_1/stream")
        listed = await client.get(f"/v1/agent/jobs/{job_id}/terminals")

    assert opened.status_code == attached.status_code == 503
    assert opened.headers["content-type"] == "application/json"
    assert opened.json() == attached.json()
    assert opened.headers[_MADE] == "term_1"
    assert _MADE not in attached.headers
    assert sandbox_manager.calls[:2] == [
        ("create", workspace_id, 30, 100),
        ("stream", workspace_id, "term_1", 0),
    ]
    assert not [call for call in sandbox_manager.calls if call[0] == "delete"]
    assert listed.status_code == 200
    assert [terminal["id"] for terminal in listed.json()["terminals"]] == ["term_1"]


async def test_a_failed_attach_keeps_its_own_headers_beside_the_terminals_id(
    store: FakeStorage, monkeypatch
):
    def unavailable(exc: SandboxManagerError) -> HTTPException:
        return typed_error(503, "workspace_unavailable", exc.message, **{"Retry-After": "5"})

    monkeypatch.setattr(agent_workspace, "_terminal_sandbox_manager_http_error", unavailable)
    _use(monkeypatch, _AttachFails())
    async with _client(store) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        opened = await _open(client, job_id)

    assert opened.status_code == 503
    assert opened.headers["retry-after"] == "5"
    assert opened.headers[_MADE] == "term_1"
    assert opened.json()["detail"]["error"]["type"] == "workspace_unavailable"


# -- Refusals: whatever a create or an attach refuses, opening refuses -----------


async def _someone_elses(store: FakeStorage, job_id: str, monkeypatch) -> None:
    store.jobs[job_id]["user_id"] = _OTHER


async def _not_admitted(store: FakeStorage, job_id: str, monkeypatch) -> None:
    async def withdrawn(self: Any, user_id: str) -> dict[str, Any]:
        return {"user_id": user_id, "allowed": False, "permissions": []}

    monkeypatch.setattr(_FakeOwners, "agent_access", withdrawn)


async def _repository_not_entitled(store: FakeStorage, job_id: str, monkeypatch) -> None:
    store.jobs[job_id]["repo"] = "someone/private"


async def _team_left(store: FakeStorage, job_id: str, monkeypatch) -> None:
    store.jobs[job_id]["environment_binding_id"] = "aenvb_team"
    store.revoked_team_bindings = {"aenvb_team"}


async def _no_sandbox_manager(store: FakeStorage, job_id: str, monkeypatch) -> None:
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: None)


@pytest.mark.parametrize(
    ("refuse", "status", "refused_as"),
    [
        (_someone_elses, 404, None),
        (_not_admitted, 403, None),
        (_repository_not_entitled, 403, "repo_not_allowed"),
        (_team_left, 409, None),
        (_no_sandbox_manager, 409, "workspace_unavailable"),
    ],
    ids=["foreign-chat", "not-admitted", "repository", "left-the-team", "no-sandbox-manager"],
)
async def test_opening_refuses_what_a_create_and_an_attach_refuse(
    store: FakeStorage, monkeypatch, refuse, status: int, refused_as: str | None
):
    """Each refusal is the one a create and an attach answer, before any sandbox manager call.

    A chat that never started a workspace is refused alongside every other
    workspace request, in ``test_workspace_never_started.py``.
    """
    sandbox_manager = _TerminalSessionSandboxManager()
    _use(monkeypatch, sandbox_manager)
    async with _client(store) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        await refuse(store, job_id, monkeypatch)
        opened = await _open(client, job_id)
        created = await client.post(f"/v1/agent/jobs/{job_id}/terminals", json=_SIZE)
        attached = await client.get(f"/v1/agent/jobs/{job_id}/terminals/term_1/stream")

    assert opened.status_code == status
    assert opened.headers["content-type"] == "application/json"
    assert _MADE not in opened.headers
    assert (opened.status_code, opened.json()) == (created.status_code, created.json())
    assert (opened.status_code, opened.json()) == (attached.status_code, attached.json())
    if refused_as is not None:
        assert opened.json()["detail"]["error"]["type"] == refused_as
    if refuse is _team_left:
        assert "no longer a member" in opened.json()["detail"]
    assert sandbox_manager.calls == []


async def test_opening_waits_for_a_ready_workspace_as_a_create_does(
    store: FakeStorage, monkeypatch
):
    """An attach alone does not ask for readiness; a create does, so opening does."""
    sandbox_manager = _TerminalSessionSandboxManager()
    _use(monkeypatch, sandbox_manager)
    async with _client(store) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        store.thread_workspace_readiness[store.jobs[job_id]["thread_id"]] = False
        opened = await _open(client, job_id)
        created = await client.post(f"/v1/agent/jobs/{job_id}/terminals", json=_SIZE)

    assert opened.status_code == 409
    assert opened.json()["detail"]["error"]["type"] == "workspace_not_ready"
    assert opened.json() == created.json()
    assert sandbox_manager.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"rows": 1, "cols": 80},
        {"rows": 201, "cols": 80},
        {"rows": 24, "cols": 19},
        {"rows": 24, "cols": 501},
        {"rows": "many", "cols": 80},
    ],
)
async def test_opening_bounds_a_terminal_as_a_create_does(store: FakeStorage, monkeypatch, body):
    sandbox_manager = _TerminalSessionSandboxManager()
    _use(monkeypatch, sandbox_manager)
    async with _client(store) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        opened = await _open(client, job_id, body)
        created = await client.post(f"/v1/agent/jobs/{job_id}/terminals", json=body)

    assert opened.status_code == created.status_code == 422
    assert sandbox_manager.calls == []


async def test_a_sign_in_terminal_is_refused_as_a_create_refuses_it(
    store: FakeStorage, monkeypatch
):
    """``sign_in`` on a chat that does not run on its owner's subscription."""
    sandbox_manager = _TerminalSessionSandboxManager()
    _use(monkeypatch, sandbox_manager)
    body = {**_SIZE, "sign_in": True}
    async with _client(store) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        opened = await _open(client, job_id, body)
        created = await client.post(f"/v1/agent/jobs/{job_id}/terminals", json=body)

    assert opened.status_code == 409
    assert opened.json()["detail"]["error"]["type"] == "subscription_unavailable"
    assert opened.json() == created.json()
    assert sandbox_manager.calls == []


async def test_an_opened_terminal_runs_with_the_chats_environment_as_a_created_one_does(
    monkeypatch,
):
    """A chat on an environment gets the terminal a create makes: one with its values."""
    bound = BoundEnvironment(
        binding_id="aenvb_team", variables=[EnvironmentVariable(name="TOKEN", value="v")]
    )
    job = {"id": "job", "thread_id": "thread", "environment_binding_id": "aenvb_team"}
    stream = _FiniteTerminalStream(b'event: output\ndata: {"seq":1,"data":"aGk="}\n\n')
    broker = SimpleNamespace(
        create_terminal=AsyncMock(return_value=_terminal_session_descriptor()),
        stream_terminal=AsyncMock(return_value=stream),
    )
    bindings = SimpleNamespace(get_environment_binding=AsyncMock(return_value=bound))
    store = SimpleNamespace(
        local_accounts=SimpleNamespace(get_account=AsyncMock(return_value=account_record(_OWNER))),
        environments=bindings,
    )
    authorize = AsyncMock(return_value=(job, broker))
    monkeypatch.setattr(agent_workspace, "_terminal_owner_workspace", authorize)

    response = await agent_workspace.open_agent_job_terminal(
        "job",
        Request({"type": "http", "headers": []}),
        AgentTerminalSessionCreateRequest(rows=24, cols=80),
        user={"user_id": _OWNER},
        store=store,
        app_credentials=None,
    )
    relay = response.body_iterator
    session = await relay.__anext__()
    await relay.aclose()  # type: ignore[attr-defined]

    assert response.media_type == "text/event-stream"
    event, data, end = session.split(b"\n", 2)
    assert (event, end) == (b"event: session", b"\n")
    assert json.loads(data.removeprefix(b"data: ")) == _terminal_session_descriptor()
    assert authorize.await_args.kwargs["require_ready"] is True
    bindings.get_environment_binding.assert_awaited_once_with(_OWNER, "aenvb_team")
    assert broker.create_terminal.await_args.kwargs["environment"] is bound
    broker.stream_terminal.assert_awaited_once_with("thread", "term_1", after=0, profiling=None)
    assert stream.closed is True


async def test_a_terminal_opened_as_its_owners_access_ended_is_killed_and_never_streamed(
    store: FakeStorage, monkeypatch
):
    """The create's fence still holds: a revocation that lands during the create.

    The request was admitted before the owner's access ended, so the fence
    reads the account again once the PTY exists: it reopens the owner's
    cleanup, kills the PTY and refuses. The attach is never made.
    """
    reopened: list[str] = []

    async def reopen_termination(user_id: str) -> None:
        reopened.append(user_id)

    store.local_accounts.reopen_termination = reopen_termination  # type: ignore[attr-defined]

    class _RevokedWhileCreating(_TerminalSessionSandboxManager):
        async def create_terminal(self, workspace_id: str, *, rows: int, cols: int, profiling=None):
            store.local_accounts.accounts.pop(_OWNER)
            return await super().create_terminal(
                workspace_id, rows=rows, cols=cols, profiling=profiling
            )

    sandbox_manager = _RevokedWhileCreating()
    _use(monkeypatch, sandbox_manager)
    async with _client(store) as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        opened = await _open(client, job_id)

    assert opened.status_code == 403
    assert opened.headers["content-type"] == "application/json"
    assert _MADE not in opened.headers
    assert opened.json()["detail"] == "Agent access has not been granted for this account."
    assert reopened == [_OWNER]
    assert sandbox_manager.calls == [
        ("create", workspace_id, 30, 100),
        ("delete", workspace_id, "term_1"),
    ]


# -- The stream itself: the attach's relay, after the session frame ------------


async def test_an_opened_terminals_stream_ends_at_the_owner_stream_cap_between_frames(
    store: FakeStorage, monkeypatch
):
    """Admission is checked when a stream opens, so an opened one is not open forever either."""
    sandbox_manager = _TerminalSessionSandboxManager()
    sandbox_manager.stream = _EndlessTerminalStream()  # type: ignore[assignment]
    _use(monkeypatch, sandbox_manager)
    monkeypatch.setattr(agent_workspace, "OWNER_STREAM_MAX_S", 0.1)
    async with _client(store) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        response = await asyncio.wait_for(_open(client, job_id), 5)

    assert response.status_code == 200
    session, *frames, rest = response.content.split(b"\n\n")
    assert rest == b"", "the relay stopped where a frame ends"
    assert session.startswith(b"event: session\ndata: ")
    sequences = [json.loads(frame.split(b"data: ", 1)[1])["seq"] for frame in frames]
    assert sequences == list(range(1, len(frames) + 1))
    assert sequences, "frames before the cap are relayed"
    assert sandbox_manager.stream.closed is True


async def test_an_opened_terminals_stream_ends_once_its_owner_is_not_admitted(
    store: FakeStorage, monkeypatch
):
    """The owner's session and admission are read again between frames, as on an attach."""
    sandbox_manager = _TerminalSessionSandboxManager()
    sandbox_manager.stream = _EndlessTerminalStream()  # type: ignore[assignment]
    _use(monkeypatch, sandbox_manager)
    asked: list[str] = []

    def refusing_guard(_request: Any, user_id: str):
        asked.append(user_id)

        async def admitted() -> bool:
            return False

        return admitted

    monkeypatch.setattr(agent_workspace, "owner_stream_guard", refusing_guard)
    async with _client(store) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        response = await asyncio.wait_for(_open(client, job_id), 5)

    session, frame, rest = response.content.split(b"\n\n")
    assert session.startswith(b"event: session\ndata: ")
    assert json.loads(frame.split(b"data: ", 1)[1])["seq"] == 1
    assert rest == b""
    assert asked == [_OWNER]
    assert sandbox_manager.stream.closed is True


class _Connected:
    async def is_disconnected(self) -> bool:
        return False


async def test_the_sandbox_managers_stream_is_released_if_the_client_leaves_at_the_session():
    """Leaving while the session frame is out still closes the stream already opened for it."""
    upstream = _FiniteTerminalStream(b'event: output\ndata: {"seq":1,"data":"aGk="}\n\n')
    first = b'event: session\ndata: {"id":"term_1"}\n\n'
    relay = agent_workspace._relay_terminal_stream(
        upstream,  # type: ignore[arg-type]
        _Connected(),  # type: ignore[arg-type]
        first=first,
    )

    assert await relay.__anext__() == first
    await relay.aclose()

    assert upstream.closed is True

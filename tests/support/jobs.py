"""The app, fixtures and request helpers the agent-jobs API tests share.

Mounted on ``tests.support.fake_storage.FakeStorage``. A test module imports the
fixtures it uses by name.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import (
    _MCP_ENCRYPTION_KEY,
    _OWNER,
    _TERM_LIMITS,
    FakeStorage,
)
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.owners import (
    SessionAccounts,
    on_connection,
    use_session_secret,
)
from tests.support.services import use_services
from tests.support.start_fences import fenced

from cloud_agent.api import routes as agent_jobs_router, trajectories, worker
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.app import install_environment_errors
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    FOLLOW_TERMINAL,
    LIST_TERMINALS,
    OPEN_TERMINAL,
    RESIZE_TERMINAL,
    RESUME_TERMINALS,
    SUSPEND_TERMINALS,
    TYPE_INTO_TERMINAL,
)


@pytest.fixture(autouse=True)
def _api_key_secret(monkeypatch):
    """Provide the signing secret for worker tokens and an entitled repo.

    The repo allowlist is empty by default, so these tests declare their one
    repository.
    """
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "api-test-secret")
    use_session_secret(monkeypatch)
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name,o/n,private/repo")
    # Wraps stored MCP credentials. Without it the composer offers no
    # connection, and every MCP case would pass for the wrong reason.
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _MCP_ENCRYPTION_KEY)
    yield


@pytest.fixture()
def store() -> FakeStorage:
    """Provide a fresh in-memory store."""
    return FakeStorage()


def _attach_shared_workspace(store: FakeStorage, job_id: str) -> str:
    """Give a route test the retained group a real runner would reserve."""
    job = store.jobs[job_id]
    thread_id = str(job["thread_id"])
    job["thread_sandbox"] = {
        "sandbox_id": "asbx_test",
        "thread_id": thread_id,
        "origin_thread_id": thread_id,
        "host": "runner-test",
        "generation": 1,
    }
    return thread_id


class _FakeOwners:
    """The account directory, answered in-process: every owner holds ``agent.use``."""

    async def agent_access(self, user_id: str) -> AgentAccess:
        return AgentAccess(allowed=True, permissions=["agent.use"])


def _build_app(store, *, role: str = "admin", claim_auth: bool = True):
    """Build an app with the agent's routers mounted and auth stubbed to one identity.

    ``claim_auth`` controls whether ``/worker/claim`` gets an enrolled host.
    """
    from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory

    app = FastAPI()
    use_services(app)
    app.include_router(agent_jobs_router.router)
    app.include_router(trajectories.router)
    install_domain_errors(app)
    install_environment_errors(app)
    app.dependency_overrides[get_storage] = lambda: store
    # Every owner request and claim is admitted on the account's permissions.
    app.dependency_overrides[get_owner_directory] = _FakeOwners
    # No GitHub App, the configuration most deployments start in.
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    identity = {"user_id": _OWNER, "role": role, "authenticated": True}
    # Override identity only; every request still exercises account admission.
    app.dependency_overrides[authenticate_agent_owner] = lambda: identity
    if claim_auth:
        app.dependency_overrides[worker.authenticate_host] = lambda: {
            "host": "runner-test",
            "credential_hash": "test-credential-hash",
        }
    return app


def _browser_session(store: FakeStorage) -> str:
    """A live account session for the owner, as sign-in issues one."""
    if not isinstance(getattr(store, "local_accounts", None), SessionAccounts):
        store.local_accounts = SessionAccounts()
    return store.local_accounts.sign_in(_OWNER)


@pytest_asyncio.fixture()
async def client(store: FakeStorage):
    """Mount only the agent-jobs router with auth stubbed to a fixed owner."""
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


def _claim_body(worker_id: str = "w1", **fields: Any) -> dict[str, Any]:
    """A host's claim, with the attestation every claim carries."""
    return {"worker_id": worker_id, "attestation": {}, **fields}


async def _create_job_raw(client: AsyncClient, *, model: str = "glm-5.1"):
    """Post a job and hand back the raw response, refusals included."""
    return await client.post(
        "/v1/agent/jobs",
        json=on_connection({"repo": "owner/name", "task_prompt": "fix it", "model": model}),
    )


async def _create_job(client: AsyncClient, *, model: str = "glm-5.1") -> str:
    """Create a job through the API and return its id."""
    response = await _create_job_raw(client, model=model)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _events(*events: dict[str, Any]) -> dict[str, Any]:
    """An event upload as a runner batches it, numbered in order from one."""
    return {"events": [{**event, "event_seq": seq} for seq, event in enumerate(events, 1)]}


def _thread_of(store: FakeStorage, job_id: str) -> str:
    """The conversation a job belongs to; messages are addressed to it."""
    return str(store.jobs[job_id]["thread_id"])


async def _send(
    client: AsyncClient,
    store: FakeStorage,
    job_id: str,
    body: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> Any:
    """Send a message to the conversation containing ``job_id``."""
    return await client.post(
        f"/v1/agent/threads/{_thread_of(store, job_id)}/messages", json=body, headers=headers
    )


async def _next_turn(
    client: AsyncClient,
    store: FakeStorage,
    after: str,
    body: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """End ``after``, then send a message, which is the next turn at once.

    Sent while a turn is live, it would wait in the queue.
    """
    store.jobs[after]["state"] = "succeeded"
    response = await _send(client, store, after, body, headers=headers)
    assert response.status_code == 201, response.text
    job = response.json()["job"]
    assert job is not None, response.text
    return job


def _terminal_session_descriptor(*, state: str = "running") -> dict[str, Any]:
    return {
        "id": "term_1",
        "shell": "/bin/bash",
        "state": state,
        "cwd": "/workspace",
        "rows": 24,
        "cols": 80,
        "last_seq": 2,
    }


class _FiniteTerminalStream:
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class _TerminalSessionSandboxManager(AnswersCalls):
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.suspended: set[str] = set()
        self.stream = _FiniteTerminalStream(
            b'event: output\ndata: {"seq":1,"data":"aGk="}\n\n',
            b'event: exit\ndata: {"seq":2,"exit_code":0}\n\n',
        )

    def with_start_fence(self, count_start: Any):
        return fenced(self, count_start)

    async def health(self) -> None:
        """It takes the control plane's credential."""

    async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
        return None

    @answers(OPEN_TERMINAL)
    async def create_terminal(self, asked: Asked) -> dict[str, Any]:
        size = asked.request
        self.calls.append(("create", asked.workspace_id, size.rows, size.cols))
        return _terminal_session_descriptor()

    @answers(LIST_TERMINALS)
    async def list_terminals(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("list", asked.workspace_id))
        return {"terminals": [_terminal_session_descriptor()], **_TERM_LIMITS}

    @answers(SUSPEND_TERMINALS)
    async def suspend_terminals(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("suspend_all", asked.workspace_id, asked.request.job_id))
        self.suspended.add(asked.workspace_id)
        return {"ok": True, "suspended": 1}

    @answers(RESUME_TERMINALS)
    async def resume_terminals(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("resume_all", asked.workspace_id, asked.request.job_id))
        self.suspended.discard(asked.workspace_id)
        return {"ok": True, "resumed": 1}

    @answers(FOLLOW_TERMINAL)
    async def stream_terminal(self, asked: Asked) -> Any:
        terminal_id = asked.path["terminal_id"]
        self.calls.append(("stream", asked.workspace_id, terminal_id, asked.request.after))
        return self.stream

    @answers(TYPE_INTO_TERMINAL)
    async def terminal_input(self, asked: Asked) -> dict[str, Any]:
        terminal_id = asked.path["terminal_id"]
        self.calls.append(("input", asked.workspace_id, terminal_id, asked.request.data))
        if asked.workspace_id in self.suspended:
            raise SandboxManagerError(409, "workspace terminals are suspended")
        return _terminal_session_descriptor()

    @answers(RESIZE_TERMINAL)
    async def resize_terminal(self, asked: Asked) -> dict[str, Any]:
        size = {"rows": asked.request.rows, "cols": asked.request.cols}
        self.calls.append(("resize", asked.workspace_id, asked.path["terminal_id"], *size.values()))
        return {**_terminal_session_descriptor(), **size}

    @answers(CLOSE_TERMINAL)
    async def delete_terminal(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("delete", asked.workspace_id, asked.path["terminal_id"]))
        return _terminal_session_descriptor(state="closed")


class _EndlessTerminalStream:
    """A shell that never exits, its frames cut where a network might cut them."""

    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self):
        seq = 0
        while True:
            seq += 1
            frame = f'event: output\ndata: {{"seq":{seq},"data":"aGk="}}\n\n'.encode()
            for cut in (frame[:9], frame[9:-1], frame[-1:]):
                await asyncio.sleep(0.005)
                yield cut

    async def aclose(self) -> None:
        self.closed = True

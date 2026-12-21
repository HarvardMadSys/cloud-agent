"""The app, fixtures and request helpers the agent-jobs API tests share.

Mounted on ``tests.support.fake_storage.FakeStorage``. Moved out of
``tests/servers/test_agent_jobs_api.py`` (#809); a test module that uses the
fixtures imports them by name, as pytest finds a fixture in the module's own
namespace.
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
from tests.support.owners import (
    SessionAccounts,
    on_connection,
    use_session_secret,
)

from cloud_agent.api import routes as agent_jobs_router, worker
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.api.errors import install_domain_errors


@pytest.fixture(autouse=True)
def _api_key_secret(monkeypatch):
    """Provide the signing secret for worker tokens and an entitled repo.

    The repo allowlist is deliberately empty by default (a deployment that has
    not been configured must refuse every job), so these tests declare the one
    repository they use.

    The secret is this service's own now (``AGENT_CONTROL_TOKEN_SECRET``); the
    gateway's ``API_KEY_SECRET`` never appears here. There is no settings cache
    to clear either — ``entitlement`` reads the allowlist straight from the
    environment.
    """
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "api-test-secret")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "api-test-sandbox-manager-secret")
    use_session_secret(monkeypatch)
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name,o/n,private/repo")
    # The key stored MCP credentials are wrapped under. Without it a deployment
    # can hold nobody's credential, and the composer legitimately offers
    # nothing — which would make every MCP case here pass for the wrong reason.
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
        "thread_id": thread_id,
        "origin_thread_id": thread_id,
    }
    return thread_id


# Every model id the tests submit must resolve, or create fails fast by design.
_TEST_MODELS = ("glm-5.1", "qwen-next", "m")


class _FakeOwners:
    """The account directory, answered in-process: every owner holds ``agent.use``."""

    async def agent_access(self, user_id: str) -> dict[str, Any]:
        return {"user_id": user_id, "allowed": True, "permissions": ["agent.use"]}


def _build_app(store, *, role: str = "admin", claim_auth: bool = True):
    """Build an app with the router mounted and auth stubbed to one identity.

    ``claim_auth`` controls whether an enrolled-host identity is supplied to
    ``/worker/claim``, so a test can assert that an ordinary caller is refused.
    """
    from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory

    app = FastAPI()
    app.include_router(agent_jobs_router.router)
    install_domain_errors(app)
    app.dependency_overrides[get_storage] = lambda: store
    # Every owner request and claim is admitted on the account's permissions.
    app.dependency_overrides[get_owner_directory] = _FakeOwners
    # No GitHub App by default — the configuration most deployments start in,
    # and the one where a public repository still clones fine.
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    identity = {"user_id": _OWNER, "role": role, "authenticated": True}
    # Override identity only; every request still exercises account admission.
    app.dependency_overrides[authenticate_agent_owner] = lambda: identity
    if claim_auth:
        app.dependency_overrides[worker.verify_claiming_host] = lambda: {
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

    A message sent while a turn is live waits in the queue rather than becoming
    a turn. Cases that need the second turn itself — to read its fields, pin it,
    archive it — end the turn in front first, which is what the owner's page
    waits for too.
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


class _TerminalSessionSandboxManager:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.suspended: set[str] = set()
        self.stream = _FiniteTerminalStream(
            b'event: output\ndata: {"seq":1,"data":"aGk="}\n\n',
            b'event: exit\ndata: {"seq":2,"exit_code":0}\n\n',
        )

    def with_start_seq(self, _start_seq: int | None):
        return self

    async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
        return None

    async def create_terminal(self, workspace_id: str, *, rows: int, cols: int, profiling=None):
        self.calls.append(("create", workspace_id, rows, cols))
        return _terminal_session_descriptor()

    async def list_terminals(self, workspace_id: str, *, profiling=None):
        self.calls.append(("list", workspace_id))
        return {"terminals": [_terminal_session_descriptor()], **_TERM_LIMITS}

    async def suspend_terminals(self, workspace_id: str, *, job_id: str | None = None):
        self.calls.append(("suspend_all", workspace_id, job_id))
        self.suspended.add(workspace_id)
        return {"ok": True}

    async def resume_terminals(self, workspace_id: str, *, job_id: str | None = None):
        self.calls.append(("resume_all", workspace_id, job_id))
        self.suspended.discard(workspace_id)
        return {"ok": True}

    async def resume_settled_terminals(
        self,
        workspace_id: str,
        *,
        job_id: str | None = None,
    ):
        self.calls.append(("resume_settled", workspace_id, job_id))
        self.suspended.discard(workspace_id)
        return {"ok": True}

    async def stream_terminal(
        self, workspace_id: str, terminal_id: str, *, after: int, profiling=None
    ):
        self.calls.append(("stream", workspace_id, terminal_id, after))
        return self.stream

    async def terminal_input(self, workspace_id: str, terminal_id: str, *, data: str):
        self.calls.append(("input", workspace_id, terminal_id, data))
        if workspace_id in self.suspended:
            from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

            raise SandboxManagerError(409, "workspace terminals are suspended")
        return _terminal_session_descriptor()

    async def resize_terminal(self, workspace_id: str, terminal_id: str, *, rows: int, cols: int):
        self.calls.append(("resize", workspace_id, terminal_id, rows, cols))
        return {**_terminal_session_descriptor(), "rows": rows, "cols": cols}

    async def delete_terminal(self, workspace_id: str, terminal_id: str):
        self.calls.append(("delete", workspace_id, terminal_id))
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

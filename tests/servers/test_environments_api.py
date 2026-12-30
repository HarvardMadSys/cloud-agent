"""Environment validation never reflects credentials or bypasses owner scope."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.host_calls import Asked, HostOf, terminal
from tests.support.owners import SESSIONS, account_record
from tests.support.services import use_services
from tests.support.session_requests import group_row

from cloud_agent.api import environments
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.application.workspace import chat_workspace
from cloud_agent.application.workspace.chat_workspace import ChatWorkspace
from cloud_agent.application.workspace.workspace_repositories import every_repository
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.environments.environments import EnvironmentAccessRevoked, EnvironmentNotFound
from cloud_agent.schemas.environments import EnvironmentTeamView, described
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_environment import PREPARE_ENVIRONMENT, READ_PREPARATION
from cloud_agent_shared.contract.manager_sessions import REGISTER_GROUP
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    OPEN_TERMINAL,
    READ_TERMINAL_OUTPUT,
)
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentScripts

pytestmark = pytest.mark.asyncio


#: The owner these direct calls run as, still allowed when a terminal opens.
_ALICE = SimpleNamespace(get_account=AsyncMock(return_value=account_record("alice")))

#: The start fence the stand-in store below gives every request that counts a start.
_START = 7
#: What a host is asked to end one's command.
_CLOSED = Asked("thread", NoFields(), path={"terminal_id": "term_run"})


def _counting_starts(**reads: AsyncMock) -> SimpleNamespace:
    """A sandbox store whose stopped group counts each start; ``reads`` adds what else it answers."""
    return SimpleNamespace(
        fence_workspace_start=AsyncMock(return_value=("stopped", _START)), **reads
    )


@pytest.fixture
async def client():
    repository = SimpleNamespace(
        get_environment=AsyncMock(return_value={"id": "env", "revision": 1, "variables": []}),
        get_global_environment=AsyncMock(return_value={"id": None, "revision": 0, "variables": []}),
    )
    app = FastAPI()
    use_services(app)
    app.include_router(environments.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, environments=repository
    )
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "alice"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http, repository


async def test_import_preview_exposes_only_names_and_no_store(client):
    http, repo = client
    response = await http.post(
        "/v1/agent/environment-import/preview",
        json={
            "environment_id": "env",
            "revision": 1,
            "text": 'TOKEN="demo-private-token"\nREGION=east',
        },
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "demo-private-token" not in response.text
    assert "east" not in response.text
    assert [v["name"] for v in response.json()["variables"]] == ["TOKEN", "REGION"]
    token, region = response.json()["variables"]
    assert token["secret"] is True and token["secret_allowed"] is True
    # A short value needs review before it may be kept as a secret.
    assert region["secret"] is True and region["secret_allowed"] is False
    repo.get_environment.assert_awaited_once_with("alice", "env")


async def test_import_preview_names_the_global_version_it_was_made_against(client):
    """What an import sends back, so that previewing again satisfies the check on it."""
    http, repo = client
    repo.get_global_environment.return_value = {"id": "globals", "revision": 5, "variables": []}
    for environment_id, revision in (("env", 1), (None, 5)):
        response = await http.post(
            "/v1/agent/environment-import/preview",
            json={"environment_id": environment_id, "revision": 1, "text": "REGION=east"},
        )
        assert response.json()["revision"] == revision
        assert response.json()["global_revision"] == 5


@pytest.mark.parametrize(
    "text",
    [
        "TOKEN=demo-private-token\nINVALID",
        "TOKEN=demo-private-token\nTOKEN=second",
    ],
)
async def test_invalid_import_is_atomic_and_errors_do_not_echo_values(client, text):
    http, _ = client
    response = await http.post(
        "/v1/agent/environment-import/preview",
        json={"environment_id": "env", "revision": 1, "text": text},
    )
    assert response.status_code == 422
    assert "demo-private-token" not in response.text
    assert "variables" not in response.json()


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (
            "REGION=east\nGITHUB_TOKEN=demo-private-token",
            "Variable GITHUB_TOKEN is reserved by the platform at line 2",
        ),
        (
            "REGION=east\nBUNDLE=" + "x" * 40000,
            "Variable values must be UTF-8 without NUL and at most 32 KiB at line 2",
        ),
        ("REGION=east\n1BAD=demo-private-token", "Invalid variable name at line 2"),
        # Blank lines and comments count, though the parser files them under the next line.
        ("REGION=east\n\n# note\n\n1BAD=x", "Invalid variable name at line 5"),
        ("REGION=east\r\n\r\nINVALID\r\n", "Invalid dotenv syntax at line 3"),
    ],
)
async def test_refused_import_says_which_variable_and_why(client, text, reason):
    """A .env import refused for one variable says why and on which line."""
    http, _ = client
    response = await http.post(
        "/v1/agent/environment-import/preview",
        json={"environment_id": "env", "revision": 1, "text": text},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": reason}


async def test_cross_owner_environment_is_not_visible(client):
    http, repo = client
    repo.get_environment.side_effect = EnvironmentNotFound("Environment not found")
    response = await http.get("/v1/agent/environments/foreign")
    assert response.status_code == 404
    repo.get_environment.assert_awaited_once_with("alice", "foreign")


@pytest.mark.parametrize("environment_id", ["env", None])
async def test_import_keeps_when_each_saved_variable_is_available(client, environment_id):
    """An import carries no phase, so it must not widen the one its owner chose."""
    http, repo = client
    saved = {
        "id": environment_id,
        "repo": None,
        "name": "Main",
        "revision": 3,
        "variables": [
            {"name": "BUILD", "secret": True, "phase": "setup"},
            {"name": "SERVE", "secret": False, "phase": "runtime"},
        ],
    }
    repo.get_environment.return_value = saved
    if environment_id is None:
        repo.get_global_environment.return_value = saved
    repo.save_environment = AsyncMock(return_value=saved)
    batch = {
        "environment_id": environment_id,
        "revision": 3,
        "text": "BUILD=another-value\nSERVE=another-value\nADDED=another-value",
    }
    expected = {"BUILD": "setup", "SERVE": "runtime", "ADDED": "both"}

    preview = await http.post("/v1/agent/environment-import/preview", json=batch)
    assert {v["name"]: v["phase"] for v in preview.json()["variables"]} == expected

    assert (await http.post("/v1/agent/environment-import", json=batch)).status_code == 200
    edits = repo.save_environment.await_args.kwargs["edits"]
    assert {e["name"]: e["phase"] for e in edits} == expected


async def test_withdrawn_test_owner_gets_no_credentials_or_container(monkeypatch):
    from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory

    run = {
        "id": "test-run",
        "user_id": "alice",
        "repo": "owner/repo",
        "binding_id": "bound",
        "lease_generation": 2,
    }
    repository = SimpleNamespace(
        claim_environment_run=AsyncMock(return_value=run),
        fail_environment_preflight=AsyncMock(),
        get_environment_binding=AsyncMock(),
    )
    gateway = SimpleNamespace(
        agent_access=AsyncMock(return_value=AgentAccess(allowed=False, permissions=[]))
    )
    credentials = SimpleNamespace(token_for=AsyncMock())
    app = FastAPI()
    use_services(app)
    app.include_router(environments.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, environments=repository
    )
    app.dependency_overrides[get_owner_directory] = lambda: gateway
    app.dependency_overrides[get_agent_app_credentials] = lambda: credentials
    app.dependency_overrides[environments.authenticate_host] = lambda: {
        "host": "runner",
        "credential_hash": "hash",
    }
    entitlement = AsyncMock()
    monkeypatch.setattr(environments, "_entitled", entitlement)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        response = await http.post(
            "/v1/agent/worker/environment-runs/claim",
            json={"attestation": {}},
        )
    assert response.status_code == 503
    entitlement.assert_not_awaited()
    credentials.token_for.assert_not_awaited()
    repository.get_environment_binding.assert_not_awaited()
    repository.fail_environment_preflight.assert_awaited_once_with(
        "test-run", "runner", 2, detail="Agent access has not been granted for this account."
    )


async def test_only_environment_encryption_errors_use_the_environment_handler():
    from cloud_agent.app import create_app
    from cloud_agent.environments.environments import EnvironmentEncryptionError
    from cloud_agent.source_control.source_control import SourceControlError

    app = create_app()
    use_services(app)

    @app.get("/test/source-failure")
    async def source_failure():
        raise SourceControlError("GitLab token refresh failed")

    @app.get("/test/environment-failure")
    async def environment_failure():
        raise EnvironmentEncryptionError("private encryption diagnostic")

    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as http:
        unrelated = await http.get("/test/source-failure")
        assert unrelated.status_code == 500
        assert "Environment encryption" not in unrelated.text
        own = await http.get("/test/environment-failure")
        assert own.status_code == 503
        assert own.json()["detail"] == "Environment encryption is unavailable"
        assert "private" not in own.text


async def test_invalid_environment_fields_are_located_without_echoing_values(client):
    http, _ = client
    response = await http.post(
        "/v1/agent/environments",
        json={
            "name": "Development",
            "repo": "org/repo",
            "revision": 0,
            "variables": [{"name": "DEBUG", "value": "private", "secret": True}],
        },
    )
    assert response.status_code == 422
    assert "private" not in response.text
    error = response.json()["detail"][0]
    assert error["loc"] == ["body", "variables", 0]
    assert "at least 8" in error["msg"]
    assert "input" not in error and "ctx" not in error


async def test_actions_with_one_name_are_refused_on_save_but_still_load_and_run(
    client, monkeypatch
):
    """A task's panel shows an action by its name, so two may not share one."""
    http, repository = client
    monkeypatch.setattr(environments, "_entitled", AsyncMock())
    repository.save_environment = AsyncMock(return_value={"id": "env"})
    tests = {"id": "tests", "name": "Tests", "command": "npm test", "cwd": "."}
    serve = {"id": "serve", "name": "Serve", "command": "npm run dev", "cwd": "."}
    actions = [tests, serve, {**tests, "id": "again", "name": " tests "}]
    body = {"name": "Development", "repo": "org/repo", "revision": 0, "actions": actions}

    created = await http.post("/v1/agent/environments", json=body)
    saved = await http.patch("/v1/agent/environments/env", json={**body, "revision": 1})

    for response in (created, saved):
        assert response.status_code == 422
        assert response.json() == {
            "detail": [
                {
                    "loc": ["body"],
                    "msg": "Actions 1 and 3 have the same name; give each action a name of its own",
                    "type": "value_error",
                }
            ]
        }
    repository.save_environment.assert_not_awaited()
    # One saved before the rule still reads, and still reaches the host that runs it.
    assert [a.name for a in EnvironmentScripts(actions=actions).actions] == [
        "Tests",
        "Serve",
        " tests ",
    ]
    assert len(BoundEnvironment(binding_id="binding", actions=actions).actions) == 3


async def test_completed_action_retry_never_dispatches_or_changes_the_result(monkeypatch):
    from cloud_agent.api import _owner_auth

    job = {"id": "job", "thread_id": "thread", "environment_binding_id": "bound"}
    complete = {"id": "run", "state": "succeeded", "exit_code": 0, "output": "deployed"}
    repo = SimpleNamespace(
        create_environment_action_run=AsyncMock(return_value=complete),
        update_environment_action_run=AsyncMock(),
    )
    store = SimpleNamespace(environments=repo, conversation_queries=object())
    monkeypatch.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=job))
    dispatch = AsyncMock()
    monkeypatch.setattr(environments, "open_terminals", dispatch)
    assert (
        await environments.start_action(
            "job",
            "deploy",
            idempotency_key="same",
            user={"user_id": "alice"},
            store=store,
            credentials=None,
        )
        == complete
    )
    dispatch.assert_not_awaited()
    repo.update_environment_action_run.assert_not_awaited()


@pytest.mark.parametrize("stopped", [False, True])
async def test_an_action_stopped_while_preparing_does_not_run_untracked(monkeypatch, stopped):
    """A stop that finds no terminal yet must not leave the one created after it running."""
    from cloud_agent.api import _owner_auth

    job = {
        "id": "job",
        "thread_id": "thread",
        "environment_binding_id": "bound",
        "thread_sandbox": {"host": "runner-a", "generation": 1},
    }
    starting = {"id": "run", "state": "starting", "terminal_id": None, "binding_id": "bound"}
    final = {**starting, "state": "stopped"}

    def update(_user, _run_id, change):
        # The store refuses to change a run that already ended.
        return dict(final) if stopped else {**starting, **change}

    repo = SimpleNamespace(
        create_environment_action_run=AsyncMock(return_value=starting),
        get_environment_binding=AsyncMock(return_value=BoundEnvironment(binding_id="bound")),
        update_environment_action_run=AsyncMock(side_effect=update),
    )
    close = AsyncMock(return_value=terminal(id="term_run", state="closed"))
    broker = HostOf(
        {
            OPEN_TERMINAL: AsyncMock(return_value=terminal(id="term_run")),
            CLOSE_TERMINAL: close,
        }
    )
    opened = AsyncMock(return_value=ChatWorkspace("thread", broker, every_repository(job)))
    monkeypatch.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=job))
    monkeypatch.setattr(environments, "open_terminals", opened)

    result = await environments.start_action(
        "job",
        "deploy",
        idempotency_key="key",
        user={"user_id": "alice"},
        store=SimpleNamespace(
            environments=repo,
            conversation_queries=object(),
            local_accounts=_ALICE,
        ),
        credentials=None,
    )

    assert opened.await_args.kwargs["require_ready"] is True
    if stopped:
        assert result["state"] == "stopped"
        close.assert_awaited_once_with(_CLOSED)
    else:
        assert result["terminal_id"] == "term_run"
        close.assert_not_awaited()


@pytest.mark.parametrize("answers", [True, False])
async def test_a_preparation_retry_counts_its_start_once_the_host_answered(monkeypatch, answers):
    """A host that is down prepares nothing, and its chat keeps the restore point it can move with."""
    from cloud_agent.api import _owner_auth
    from cloud_agent.domain.sandbox_group import TerminalControlRoute
    from cloud_agent.sandbox_manager import sandbox_manager_routing
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    group = group_row("thread", state="stopped", host="runner-a", start_seq=_START - 1)
    job = {
        "id": "job",
        "user_id": "alice",
        "thread_id": "thread",
        "environment_binding_id": "bound",
        "thread_sandbox": group,
    }
    route = TerminalControlRoute(
        thread_id="thread",
        workspace_ready=True,
        terminal_resume_pending=False,
        group_state="stopped",
        host_revoked=False,
        host={"host": "runner-a", "sandbox_manager_url": "http://runner-a.test:8092"},
    )
    sandbox = _counting_starts(terminal_control_route=AsyncMock(return_value=route))
    repo = SimpleNamespace(
        get_environment_binding=AsyncMock(return_value=BoundEnvironment(binding_id="bound")),
        record_environment_preparation=AsyncMock(),
    )
    receipt = {"binding_id": "bound", "container_id": "c1", "boot_id": "b1", "steps": []}

    def with_start_fence(count_start):
        async def prepare_environment(_asked):
            assert await count_start() == _START
            return receipt

        return HostOf({PREPARE_ENVIRONMENT: prepare_environment})

    registered = AsyncMock(
        return_value={"ok": True, "sandbox_id": "sandbox", "member_count": 1},
        side_effect=None if answers else SandboxManagerError(503, "unavailable"),
    )
    broker = HostOf({REGISTER_GROUP: registered})
    broker.with_start_fence = with_start_fence
    monkeypatch.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=job))
    monkeypatch.setattr(environments, "_job_entitled", AsyncMock())
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: broker)
    app = FastAPI()
    use_services(app)
    app.include_router(environments.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        environments=repo,
        conversation_queries=object(),
        sandbox=sandbox,
        host_pool=SimpleNamespace(host_for_job=AsyncMock(return_value=route.host)),
    )
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "alice"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        path = "/v1/agent/jobs/job/thread/environment/retry"
        response = await http.post(path)
        streamed = await http.post(path, headers={"Accept": "text/event-stream"})

    assert registered.await_count == 2
    if answers:
        assert (response.status_code, response.json()) == (200, receipt)
        # A client that reads a stream hears at once that the scripts run, which can take minutes.
        assert streamed.headers["content-type"].startswith("text/event-stream")
        progress, answer = (
            json.loads(frame.partition("data: ")[2])
            for frame in streamed.text.strip().split("\n\n")
        )
        assert progress == {"state": "preparing"}
        assert answer == {"status": 200, "body": receipt}
        assert (
            sandbox.fence_workspace_start.await_args_list
            == [call(thread_id="thread", host="runner-a", generation=3)] * 2
        )
    else:
        assert response.status_code == streamed.status_code == 503
        sandbox.fence_workspace_start.assert_not_awaited()


async def test_a_host_that_refuses_a_preparation_retry_is_told_of_in_the_stream(monkeypatch):
    """The stream has begun by then, so the refusal is its answer."""
    from cloud_agent.api import _owner_auth
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    job = {"id": "job", "thread_id": "thread", "environment_binding_id": "bound"}
    refused = SandboxManagerError(503, "Host is restarting")
    host = HostOf({PREPARE_ENVIRONMENT: AsyncMock(side_effect=refused)})
    repo = SimpleNamespace(
        get_environment_binding=AsyncMock(return_value=BoundEnvironment(binding_id="bound")),
        record_environment_preparation=AsyncMock(),
    )
    monkeypatch.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=job))
    monkeypatch.setattr(environments, "_job_entitled", AsyncMock())
    opened = AsyncMock(return_value=ChatWorkspace("thread", host, every_repository(job)))
    monkeypatch.setattr(ChatWorkspace, "at_host", opened)
    app = FastAPI()
    use_services(app)
    app.include_router(environments.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        environments=repo, conversation_queries=object()
    )
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "alice"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        path = "/v1/agent/jobs/job/thread/environment/retry"
        plain = await http.post(path)
        streamed = await http.post(path, headers={"Accept": "text/event-stream"})

    assert (plain.status_code, plain.json()) == (503, {"detail": "Host is restarting"})
    assert streamed.status_code == 200
    answer = json.loads(streamed.text.strip().split("\n\n")[-1].partition("data: ")[2])
    assert answer == {"status": 503, "body": plain.json()}
    repo.record_environment_preparation.assert_not_awaited()


@pytest.mark.parametrize("operation", ["action_status", "stop_action"])
async def test_lost_terminal_becomes_an_explicit_unknown_result_not_an_endless_404(
    monkeypatch, operation
):
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    run = {"id": "run", "state": "running", "terminal_id": "term_run"}
    repo = SimpleNamespace(
        get_environment_action_run=AsyncMock(return_value=run),
        update_environment_action_run=AsyncMock(
            side_effect=lambda user, run_id, update: {**run, **update}
        ),
    )
    missing = AsyncMock(side_effect=SandboxManagerError(404, "terminal missing"))
    broker = HostOf({READ_TERMINAL_OUTPUT: missing, CLOSE_TERMINAL: missing})
    monkeypatch.setattr(
        environments,
        "_action_context",
        AsyncMock(return_value=({"id": "job", "thread_id": "thread"}, broker)),
    )
    result = await getattr(environments, operation)(
        "run", user={"user_id": "alice"}, store=SimpleNamespace(environments=repo), credentials=None
    )
    assert result["state"] == "unknown"
    assert result["exit_code"] is None
    assert "will not be replayed" in result["output"]
    repo.update_environment_action_run.assert_awaited_once()


async def test_a_member_who_left_the_team_can_still_stop_an_action(monkeypatch):
    """Stopping only ends a process, so it is allowed as closing a terminal is."""
    from cloud_agent.api import _owner_auth

    run = {
        "id": "run",
        "job_id": "job",
        "binding_id": "bound",
        "state": "running",
        "terminal_id": "term_run",
    }
    job = {
        "id": "job",
        "thread_id": "thread",
        "environment_binding_id": "bound",
        "environment_required": True,
    }
    repo = SimpleNamespace(
        get_environment_action_run=AsyncMock(return_value=run),
        update_environment_action_run=AsyncMock(side_effect=lambda u, i, update: {**run, **update}),
        require_binding_access=AsyncMock(side_effect=EnvironmentAccessRevoked("left the team")),
    )
    close = AsyncMock(return_value=terminal(id="term_run", state="closed"))
    broker = HostOf(
        {
            READ_TERMINAL_OUTPUT: AsyncMock(return_value=terminal(output="so far")),
            CLOSE_TERMINAL: close,
        }
    )
    broker.with_start_fence = lambda _count_start: broker
    monkeypatch.setattr(_owner_auth, "_owned_job", AsyncMock(return_value=job))
    monkeypatch.setattr(chat_workspace, "registered_host", AsyncMock(return_value=broker))

    result = await environments.stop_action(
        "run",
        user={"user_id": "alice"},
        store=SimpleNamespace(environments=repo, conversation_queries=object()),
        credentials=None,
    )

    assert result["state"] == "stopped"
    close.assert_awaited_once_with(_CLOSED)


@pytest.mark.parametrize(("answered", "shown"), [(401, 503), (403, 503), (409, 409)])
async def test_a_hosts_own_refusal_never_reads_as_the_owners_session_ending(
    client, answered, shown
):
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    http, repo = client
    repo.get_environment.side_effect = SandboxManagerError(answered, "manager refused")
    response = await http.get("/v1/agent/environments/env")
    assert response.status_code == shown


async def test_action_status_recovers_the_persisted_terminal_exit(monkeypatch):
    run = {"id": "run", "state": "running", "terminal_id": "term_run"}
    repo = SimpleNamespace(
        get_environment_action_run=AsyncMock(return_value=run),
        update_environment_action_run=AsyncMock(side_effect=lambda u, i, update: {**run, **update}),
    )
    exited = terminal(state="exited", exit_code=0, output="done")
    broker = HostOf({READ_TERMINAL_OUTPUT: AsyncMock(return_value=exited)})
    monkeypatch.setattr(
        environments,
        "_action_context",
        AsyncMock(return_value=({"id": "job", "thread_id": "thread"}, broker)),
    )
    result = await environments.action_status(
        "run", user={"user_id": "alice"}, store=SimpleNamespace(environments=repo), credentials=None
    )
    assert result["state"] == "succeeded" and result["exit_code"] == 0


async def test_empty_binding_terminal_does_not_prepare_or_interrupt_a_running_turn(monkeypatch):
    from starlette.requests import Request

    from cloud_agent.api import workspace
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
    from cloud_agent.schemas.workspace import AgentTerminalSessionCreateRequest
    from cloud_agent_shared.environment import BoundEnvironment

    job = {
        "id": "job",
        "thread_id": "thread",
        "state": "running",
        "environment_binding_id": "empty",
        "thread_sandbox": {"host": "runner-a", "generation": 1},
    }
    prepare = AsyncMock(side_effect=SandboxManagerError(409, "SessionBusy"))
    open_one = AsyncMock(return_value=terminal())
    broker = HostOf({PREPARE_ENVIRONMENT: prepare, OPEN_TERMINAL: open_one})
    store = SimpleNamespace(
        local_accounts=_ALICE,
        conversation_queries=object(),
        environments=SimpleNamespace(
            get_environment_binding=AsyncMock(return_value=BoundEnvironment(binding_id="empty"))
        ),
    )
    opened = AsyncMock(return_value=ChatWorkspace("thread", broker, every_repository(job)))
    monkeypatch.setattr(workspace, "_owned_job", AsyncMock(return_value=job))
    monkeypatch.setattr(workspace, "open_terminals", opened)
    response = await workspace.create_agent_job_terminal(
        "job",
        Request({"type": "http", "headers": []}),
        AgentTerminalSessionCreateRequest(rows=24, cols=80),
        user={"user_id": "alice"},
        store=store,
        app_credentials=None,
    )
    assert response.status_code == 200
    prepare.assert_not_awaited()
    (asked,) = open_one.await_args.args
    assert asked.request.environment is None


async def test_test_retry_returns_original_before_github_or_latest_config(monkeypatch):
    from cloud_agent.api.deps import get_agent_app_credentials

    monkeypatch.setenv("AGENT_REPOSITORY_ENVIRONMENTS_ENABLED", "false")
    original = {"id": "run", "base_sha": "a" * 40, "state": "queued"}
    repository = SimpleNamespace(
        find_environment_run=AsyncMock(return_value=original), get_environment=AsyncMock()
    )
    app = FastAPI()
    use_services(app)
    app.include_router(environments.router)
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "alice"}
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, environments=repository
    )
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    entitlement = AsyncMock()
    monkeypatch.setattr(environments, "_entitled", entitlement)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/v1/agent/environment-runs",
            headers={"Idempotency-Key": "same"},
            json={
                "environment_id": "env",
                "environment_revision": 1,
                "global_revision": 0,
                "ref": "dev",
            },
        )
    assert response.status_code == 201 and response.json() == original
    repository.get_environment.assert_not_awaited()
    entitlement.assert_not_awaited()


async def test_workspace_get_only_reads_and_redacts_without_persistence(monkeypatch):
    repository = SimpleNamespace(
        workspace_environment_view=AsyncMock(
            return_value={"binding_id": "bound", "required": True}
        ),
        redact_environment_steps=AsyncMock(return_value=[{"output": "masked"}]),
        record_environment_preparation=AsyncMock(),
        get_environment_binding=AsyncMock(),
    )
    store = SimpleNamespace(environments=repository, conversation_queries=None, host_pool=None)
    monkeypatch.setattr(
        "cloud_agent.api._owner_auth._owned_job", AsyncMock(return_value={"thread_id": "thread"})
    )
    step = {"phase": "setup", "state": "succeeded", "output": "private"}
    status = {"binding_id": "bound", "steps": [step], "ready": True}
    broker = HostOf({READ_PREPARATION: AsyncMock(return_value=status)})
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_job",
        AsyncMock(return_value=broker),
    )
    result = await environments.workspace_environment("job", user={"user_id": "alice"}, store=store)
    assert result["steps"] == [{"output": "masked"}]
    repository.redact_environment_steps.assert_awaited_once_with("alice", "bound", [step])
    repository.record_environment_preparation.assert_not_awaited()
    repository.get_environment_binding.assert_not_awaited()


async def test_a_team_environment_is_created_for_its_team_and_refusals_say_why(monkeypatch):
    from cloud_agent.environments.environments import EnvironmentForbidden

    repository = SimpleNamespace(
        save_environment=AsyncMock(
            side_effect=[
                {"id": "env", "team": {"id": "ateam_1", "name": "Platform"}},
                EnvironmentForbidden(
                    "Only the team's owner and admins can change its environments"
                ),
                {"id": "env", "team": {"id": "ateam_1", "name": "Platform"}},
            ]
        )
    )
    app = FastAPI()
    use_services(app)
    app.include_router(environments.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, environments=repository
    )
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "alice"}
    monkeypatch.setattr(environments, "_entitled", AsyncMock())
    body = {"name": "Shared", "repo": "org/app", "revision": 0, "team_id": "ateam_1"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        created = await http.post("/v1/agent/environments", json=body)
        refused = await http.patch("/v1/agent/environments/env", json={**body, "revision": 1})
        saved = await http.patch("/v1/agent/environments/env", json={**body, "revision": 1})

    assert created.status_code == 201
    assert repository.save_environment.await_args_list[0].kwargs["team_id"] == "ateam_1"
    assert refused.status_code == 403
    assert refused.json() == {
        "detail": "Only the team's owner and admins can change its environments"
    }
    assert refused.headers["cache-control"] == "no-store"
    # Saving an existing environment never moves it to another owner.
    assert saved.status_code == 200
    assert repository.save_environment.await_args_list[2].kwargs["team_id"] is None


async def test_a_described_answer_is_sent_exactly_as_the_dictionary_was():
    """The schema names the model; the body keeps the store's keys, order and time format."""
    built = {"name": "Platform", "at": datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=UTC), "id": "é"}
    app = FastAPI()
    use_services(app)

    @app.get("/plain")
    async def plain() -> dict[str, Any]:
        return built

    @app.get("/described", response_model=described(EnvironmentTeamView))
    async def answer() -> dict[str, Any]:
        return built

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        expected = (await http.get("/plain")).content
        assert (await http.get("/described")).content == expected
    schema = app.openapi()["paths"]["/described"]["get"]["responses"]["200"]["content"]
    assert schema["application/json"]["schema"] == {
        "$ref": "#/components/schemas/EnvironmentTeamView"
    }

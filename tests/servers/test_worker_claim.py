"""What a claim checks before a host gets a turn, and what it hands over."""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.owners import CONNECTION_ID, connection_row
from tests.support.services import use_services
from tests.support.storage import AllCapabilities, EmptyAttachments

from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.api import routes as agent_jobs_router, worker as agent_worker
from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api.deps import (
    get_agent_app_credentials,
    get_owner_directory,
    get_storage,
)
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application import conversation_access
from cloud_agent.application.turns import turn_claim
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.domain.turn_endings import Tries, wait_before_retry

pytestmark = pytest.mark.asyncio

_JOB = "ajob_0001"
_ATTEMPT = 100
_GENERATION = 1
_KEY_SECRET = "claim-test-connection-encryption-key"


class _ClaimStore(EmptyAttachments, AllCapabilities):
    """Only the surface ``worker_claim`` touches."""

    def __init__(self, *, queued: bool = True, connection_id: str | None = CONNECTION_ID) -> None:
        self.queued = queued
        self.connection_id = connection_id
        self.released: list[tuple[str, int]] = []
        self.retry_delays: list[float] = []
        self.release_reasons: list[str] = []
        self.failed: list[str] = []
        self.failure_details: list[str | None] = []
        #: Which connections were read, and so whose key could have been touched.
        self.connection_reads: list[str] = []

    async def get_model_connection(self, *, user_id: str, connection_id: str):
        self.connection_reads.append(connection_id)
        return connection_row(user_id, connection_id=connection_id)

    async def claim_job(
        self,
        *,
        worker_id: str,
        lease_ttl_seconds: float,
        host: str,
        host_credential_hash: str,
        claim_attestation: dict[str, Any] | None = None,
        expected_deployment_sha: str | None = None,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
        writes_records: bool = False,
    ) -> dict[str, Any] | None:
        if not self.queued:
            return None
        self.queued = False
        return {
            "id": _JOB,
            "thread_id": "athr_1",
            "parent_job_id": None,
            "turn_no": 1,
            "attempt_id": _ATTEMPT,
            "attempt_no": 1,
            "lease_generation": _GENERATION,
            "user_id": "user-owner",
            "repo": "owner/name",
            "base_sha": "a" * 40,
            "task_prompt": "fix it",
            "runtime": "claude-code",
            "model": "glm-5.1",
            "model_connection_id": self.connection_id,
            "mcp_servers": ["docs"],
            "metadata": {},
        }

    async def list_mcp_bindings(self, *, thread_id: str) -> list[dict[str, Any]]:
        """This fixture has no account MCP connections."""
        return []

    async def release_claim(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int | None = None,
        reason: str = "credential_unavailable",
        retry_after_seconds: float | None = None,
    ) -> bool:
        self.released.append((job_id, attempt_id))
        self.release_reasons.append(reason)
        assert retry_after_seconds is None, "the rules say how long the turn waits"
        self.retry_delays.append(wait_before_retry(reason, Tries(attempt_no=1)))
        return True

    async def transition(self, *, job_id: str, to_state: str, **kwargs: Any) -> bool:
        assert to_state == "failed"
        self.failed.append(job_id)
        self.failure_details.append(kwargs.get("detail"))
        return True


class _Owners:
    """The account's Agent access decision, as the claim re-reads it."""

    def __init__(
        self,
        *,
        permissions: tuple[str, ...] = ("agent.use",),
        error: OwnerDirectoryError | None = None,
    ) -> None:
        self.permissions = list(permissions)
        self.error = error
        self.asked: list[str] = []

    async def agent_access(self, user_id: str) -> AgentAccess:
        self.asked.append(user_id)
        if self.error is not None:
            raise self.error
        return AgentAccess(allowed=bool(self.permissions), permissions=self.permissions)


def _app(store: _ClaimStore, owners: _Owners | None = None) -> FastAPI:
    app = FastAPI()
    use_services(app)
    app.include_router(agent_jobs_router.router)
    install_domain_errors(app)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    # Every claim asks the directory again whether the owner may use Agent.
    resolved = owners if owners is not None else _Owners()
    app.dependency_overrides[get_owner_directory] = lambda: resolved
    app.dependency_overrides[agent_worker.authenticate_host] = lambda: {
        "host": "runner-test",
        "credential_hash": "test-credential-hash",
    }
    return app


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "claim-test-secret")
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _KEY_SECRET)
    yield


@pytest_asyncio.fixture()
async def claim():
    """Return a helper that drives one claim against a fresh app."""

    async def _drive(store: _ClaimStore, owners: _Owners | None = None):
        transport = ASGITransport(app=_app(store, owners))
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(
                "/v1/agent/worker/claim", json={"worker_id": "w1", "attestation": {}}
            )

    return _drive


async def test_a_turn_with_no_connection_ends_with_no_other_credential(claim):
    """There is nothing else to run it on, and handing it back would only repeat this."""
    store = _ClaimStore(connection_id=None)

    response = await claim(store)

    assert response.status_code == 403
    error = response.json()["detail"]["error"]
    assert (error["type"], error["reason"]) == ("model_connection_unusable", "no_connection")
    assert "worker_token" not in response.json()
    assert store.failed == [_JOB]
    assert store.released == []
    assert store.connection_reads == []


async def test_a_turn_whose_connection_was_deleted_ends_with_that_reason(claim, monkeypatch):
    store = _ClaimStore()

    async def deleted(*, user_id: str, connection_id: str):
        store.connection_reads.append(connection_id)
        return None

    monkeypatch.setattr(store, "get_model_connection", deleted)
    response = await claim(store)

    assert response.status_code == 403
    assert response.json()["detail"]["error"]["reason"] == "not_found"
    assert store.failed == [_JOB]
    assert store.released == []


async def test_a_deployment_that_cannot_read_the_key_hands_the_claim_back(claim, monkeypatch):
    """The key's cipher is the operator's problem, never a verdict on the owner's turn."""
    from cloud_agent.crypto.credential_cipher import CredentialCipherError

    store = _ClaimStore()

    def unreadable() -> Any:
        raise CredentialCipherError("no key")

    monkeypatch.setattr(
        "cloud_agent.application.models.model_connections.model_connection_cipher", unreadable
    )
    response = await claim(store)

    assert response.status_code == 503, response.text
    assert store.released == [(_JOB, _ATTEMPT)]
    assert store.failed == []


async def test_an_empty_queue_never_reads_a_connection(claim):
    """No work, no credential."""
    store = _ClaimStore(queued=False)

    response = await claim(store)

    assert response.status_code == 200
    assert response.json() is None
    assert store.connection_reads == []


async def test_claim_delivers_the_threads_plugins(claim, monkeypatch):
    store = _ClaimStore()
    plugins = [{"plugin": "reviewer@team-tools", "marketplace": "owner/plugins"}]
    original = store.claim_job

    async def claim_with_plugins(**kwargs):
        job = await original(**kwargs)
        assert job is not None
        return {**job, "plugins": plugins}

    monkeypatch.setattr(store, "claim_job", claim_with_plugins)
    response = await claim(store)

    assert response.status_code == 200, response.text
    assert response.json()["plugins"] == plugins


async def test_a_claim_says_that_the_owner_is_shown_a_wait_for_their_sign_in(claim):
    """A host fails the turn at once without it (``turn/sign_in_wait.py``)."""
    response = await claim(_ClaimStore())
    assert response.status_code == 200, response.text
    assert response.json()["waits_for_sign_in"] is True


async def test_a_claim_says_that_the_stages_of_a_startup_are_read(claim):
    """A host sends no ``stage`` event without it (``turn/startup_stages.py``)."""
    response = await claim(_ClaimStore())
    assert response.status_code == 200, response.text
    assert response.json()["reads_stages"] is True


async def test_an_owner_whose_agent_access_was_withdrawn_is_not_run(claim):
    """Queued work does not outlive its owner's access."""
    store, owners = _ClaimStore(), _Owners(permissions=())

    response = await claim(store, owners)

    assert response.status_code == 403
    assert response.json()["detail"]["error"]["type"] == "agent_access_denied"
    assert owners.asked == ["user-owner"]
    assert store.connection_reads == []
    assert store.failed == [_JOB]
    assert store.released == []


async def test_an_unconfirmed_agent_access_hands_the_job_back(claim):
    """No answer is not permission, and not a verdict on the owner either."""
    store = _ClaimStore()
    owners = _Owners(error=OwnerDirectoryError("account store unreachable"))

    response = await claim(store, owners)

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "agent_access_unavailable"
    assert store.connection_reads == []
    assert store.failed == []
    assert store.released == [(_JOB, _ATTEMPT)]
    assert store.retry_delays == [30]


@pytest.mark.parametrize("refusal", ["not_allowed", "unavailable"])
async def test_a_repository_refusal_is_decided_before_any_credential(claim, monkeypatch, refusal):
    """A job that cannot run reads no key: ended or delayed, no credential is in play."""
    from cloud_agent.source_control.entitlement import RepoAccessUnavailable, RepoNotAllowed

    async def refused(*args: Any, **kwargs: Any) -> None:
        if refusal == "not_allowed":
            raise RepoNotAllowed("owner/name is no longer reachable by its owner")
        raise RepoAccessUnavailable("GitHub is temporarily unavailable")

    monkeypatch.setattr(conversation_access, "require_entitled_repo", refused)
    store = _ClaimStore()

    response = await claim(store)

    assert response.status_code == (403 if refusal == "not_allowed" else 503)
    assert store.connection_reads == []
    if refusal == "not_allowed":
        assert response.json()["detail"]["error"]["type"] == "repo_not_allowed"
        assert store.failed == [_JOB]
        assert store.released == []
    else:
        assert store.failed == []
        assert store.retry_delays == [30]


@pytest.mark.parametrize("failing_step", ["mcp_bindings", "response", "json", "too_slow"])
async def test_an_unexpected_failure_after_the_claim_hands_the_job_back(
    claim, monkeypatch, failing_step
):
    """A claim that cannot be assembled must not be left holding the job."""
    store = _ClaimStore()

    async def broken_read(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("the store dropped the connection")

    async def slow_read(*_args: Any, **_kwargs: Any) -> Any:
        await asyncio.sleep(5)
        return []

    # Stored values the response model will not accept, and that JSON cannot carry.
    metadata: Any = ["not", "a", "mapping"]
    if failing_step == "json":
        metadata = {"half": "\ud800"}  # half of a surrogate pair

    if failing_step == "mcp_bindings":
        monkeypatch.setattr(turn_claim, "resolve_for_thread", broken_read)
    elif failing_step == "too_slow":
        # Past this the host has dropped the request, so no answer would reach it.
        monkeypatch.setattr(agent_worker, "CLAIM_HAND_OVER_DEADLINE_S", 0.05)
        monkeypatch.setattr(turn_claim, "resolve_for_thread", slow_read)
    else:
        original_claim = store.claim_job

        async def claim_the_response_refuses(**kwargs: Any) -> dict[str, Any] | None:
            job = await original_claim(**kwargs)
            assert job is not None
            return {**job, "metadata": metadata}

        monkeypatch.setattr(store, "claim_job", claim_the_response_refuses)

    response = await claim(store)

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "claim_failed"
    # A database restart can be what failed it: the host is told when to retry.
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)
    assert store.released == [(_JOB, _ATTEMPT)]
    assert store.release_reasons == ["claim_failed"]
    assert store.retry_delays == [30]
    assert store.failed == []


@pytest.mark.parametrize(("failure", "tries"), [("outage", 3), ("long outage", 2), ("bug", 1)])
async def test_a_claim_is_given_back_again_while_the_database_is_out_of_reach(
    claim, monkeypatch, failure, tries
):
    """A restart fails the hand-over and the return after it. The turn showed as running then."""
    store = _ClaimStore()
    release = store.release_claim
    asked: list[dict[str, Any]] = []

    async def cut(*_args: Any, **_kwargs: Any) -> Any:
        raise asyncpg.AdminShutdownError("terminating connection due to administrator command")

    async def release_once_it_answers(**fence: Any) -> bool:
        asked.append(fence)
        if failure == "bug":
            raise RuntimeError("not an outage")
        if failure == "long outage" and len(asked) == tries:
            await asyncio.sleep(5)
        return await (cut() if len(asked) < tries else release(**fence))

    monkeypatch.setattr(agent_worker, "CLAIM_HAND_OVER_DEADLINE_S", 0.2)
    monkeypatch.setattr(agent_worker, "CLAIM_RETURN_S", 0.3)
    monkeypatch.setattr(agent_worker, "CLAIM_RETURN_PAUSE_S", 0.01)
    monkeypatch.setattr(turn_claim, "resolve_for_thread", cut)
    monkeypatch.setattr(store, "release_claim", release_once_it_answers)

    response = await claim(store)

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "claim_failed"
    assert len(asked) == tries
    assert store.released == ([(_JOB, _ATTEMPT)] if failure == "outage" else [])
    # Every try names the attempt and its lease, so none can end a later one.
    assert {(fence["attempt_id"], fence["lease_generation"]) for fence in asked} == {
        (_ATTEMPT, _GENERATION)
    }


@pytest.mark.parametrize("broker_state", ["unreachable-broker", "ready"])
async def test_environment_claim_requires_a_reachable_broker(monkeypatch, broker_state):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
    from cloud_agent_shared.environment import BoundEnvironment, EnvironmentVariable

    store = _ClaimStore()
    original_claim = store.claim_job

    async def bound_claim(**kwargs):
        result = await original_claim(**kwargs)
        return {**result, "environment_binding_id": "frozen-binding"}

    monkeypatch.setattr(store, "claim_job", bound_claim)
    store.environment_for_claim = AsyncMock(
        return_value=BoundEnvironment(
            binding_id="frozen-binding",
            variables=[EnvironmentVariable(name="TOKEN", value="private-example")],
        )
    )
    broker = SimpleNamespace(require_reachable=AsyncMock())
    if broker_state == "unreachable-broker":
        broker.require_reachable.side_effect = SandboxManagerError(
            503, "Sandbox manager is unavailable"
        )
    route = AsyncMock(return_value=broker)
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_job", route
    )
    body = {"worker_id": "w1", "attestation": {"runner_capabilities": []}}
    async with AsyncClient(
        transport=ASGITransport(app=_app(store)), base_url="http://test"
    ) as client:
        response = await client.post("/v1/agent/worker/claim", json=body)
    if broker_state == "ready":
        assert response.status_code == 200, response.text
        assert response.json()["environment"]["binding_id"] == "frozen-binding"
        assert response.json()["environment"]["variables"][0]["value"] == "private-example"
        assert store.connection_reads == [CONNECTION_ID]
        assert store.released == []
        broker.require_reachable.assert_awaited_once()
    else:
        assert response.status_code == 503, response.text
        assert "private-example" not in response.text
        assert store.released == [(_JOB, _ATTEMPT)]
        assert store.retry_delays == [30]
        assert store.connection_reads == []
        assert store.failed == []


async def test_a_team_environment_its_owner_lost_fails_the_turn_before_any_credential(
    monkeypatch,
):
    """Leaving the team ends the chat's use of its Secrets; no host change helps."""
    from unittest.mock import AsyncMock

    from cloud_agent.environments.environments import EnvironmentAccessRevoked

    store = _ClaimStore()
    original_claim = store.claim_job

    async def bound_claim(**kwargs):
        result = await original_claim(**kwargs)
        return {**result, "environment_binding_id": "team-binding"}

    monkeypatch.setattr(store, "claim_job", bound_claim)
    store.environment_for_claim = AsyncMock(
        side_effect=EnvironmentAccessRevoked(
            "This chat uses an environment of a team you are no longer a member of"
        )
    )
    body = {"worker_id": "w1", "attestation": {"runner_capabilities": []}}
    async with AsyncClient(
        transport=ASGITransport(app=_app(store)), base_url="http://test"
    ) as client:
        response = await client.post("/v1/agent/worker/claim", json=body)

    assert response.status_code == 403, response.text
    assert response.json()["detail"]["error"]["type"] == "team_environment_revoked"
    assert store.failed == [_JOB]
    assert store.released == []
    assert store.connection_reads == []


async def test_a_new_workspace_is_handed_its_environments_snapshot(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from cloud_agent_shared.environment import BoundEnvironment

    image = "ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:" + "a" * 64
    store = _ClaimStore()
    original_claim = store.claim_job

    async def bound_claim(**kwargs):
        result = await original_claim(**kwargs)
        return {**result, "environment_binding_id": "frozen-binding"}

    monkeypatch.setattr(store, "claim_job", bound_claim)
    store.environment_for_claim = AsyncMock(
        return_value=BoundEnvironment(
            binding_id="frozen-binding",
            setup_script="npm ci",
            update_script="npm run generate",
            setup_fingerprint="f" * 64,
        )
    )
    snapshot = {"snapshot_id": "5" * 32}
    store.environment_snapshots = SimpleNamespace(
        snapshot_for_claim=AsyncMock(return_value=snapshot)
    )
    broker = SimpleNamespace(require_reachable=AsyncMock())
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_job",
        AsyncMock(return_value=broker),
    )
    body = {
        "worker_id": "w1",
        "attestation": {"runner_capabilities": [], "sandbox_image_digest": image},
    }
    async with AsyncClient(
        transport=ASGITransport(app=_app(store)), base_url="http://test"
    ) as client:
        response = await client.post("/v1/agent/worker/claim", json=body)
    assert response.status_code == 200, response.text
    environment = response.json()["environment"]
    assert environment["update_script"] == "npm run generate"
    assert environment["setup_fingerprint"] == "f" * 64
    assert response.json()["environment_snapshot"] == snapshot
    store.environment_snapshots.snapshot_for_claim.assert_awaited_once_with(
        user_id="user-owner", binding_id="frozen-binding", base_image=image
    )


async def test_a_runner_reports_what_its_new_workspace_did_with_a_snapshot(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from cloud_agent.tokens import mint_worker_token

    store = _ClaimStore()
    store.environment_snapshots = SimpleNamespace(record_use=AsyncMock(return_value=True))
    token = mint_worker_token(job_id=_JOB, attempt_id=_ATTEMPT, lease_generation=_GENERATION)
    async with AsyncClient(
        transport=ASGITransport(app=_app(store)), base_url="http://test"
    ) as client:
        response = await client.post(
            f"/v1/agent/worker/jobs/{_JOB}/environment-snapshot",
            json={"snapshot_id": None, "outcome": "absent", "base_sha": "b" * 40},
            headers={"Authorization": f"Bearer {token}"},
        )
        refused = await client.post(
            f"/v1/agent/worker/jobs/{_JOB}/environment-snapshot",
            json={"snapshot_id": None, "outcome": "something", "base_sha": None},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 204, response.text
    # Fenced by the store to the attempt the token names.
    store.environment_snapshots.record_use.assert_awaited_once_with(
        job_id=_JOB,
        attempt_id=_ATTEMPT,
        lease_generation=_GENERATION,
        snapshot_id=None,
        outcome="absent",
        base_sha="b" * 40,
    )
    assert refused.status_code == 422


async def test_a_snapshot_report_from_a_token_that_lost_its_lease_is_refused():
    """A worker token names its attempt's fence and never expires."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from cloud_agent.tokens import mint_worker_token

    async def record_use(**report: Any) -> bool:
        return (report.get("attempt_id"), report.get("lease_generation")) == (
            _ATTEMPT,
            _GENERATION,
        )

    store = _ClaimStore()
    store.environment_snapshots = SimpleNamespace(record_use=AsyncMock(side_effect=record_use))
    stale = mint_worker_token(
        job_id=_JOB, attempt_id=_ATTEMPT + 1, lease_generation=_GENERATION + 1
    )
    async with AsyncClient(
        transport=ASGITransport(app=_app(store)), base_url="http://test"
    ) as client:
        response = await client.post(
            f"/v1/agent/worker/jobs/{_JOB}/environment-snapshot",
            json={"snapshot_id": "a" * 32, "outcome": "invalid", "base_sha": None},
            headers={"Authorization": f"Bearer {stale}"},
        )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"]["type"] == "lease_lost"
    store.environment_snapshots.record_use.assert_awaited_once_with(
        job_id=_JOB,
        attempt_id=_ATTEMPT + 1,
        lease_generation=_GENERATION + 1,
        snapshot_id="a" * 32,
        outcome="invalid",
        base_sha=None,
    )


async def test_an_ssh_claim_survives_a_group_that_kept_many_forks(monkeypatch):
    """Every Fork leaves a membership row, deleted or failed, and the state lists them all."""
    from unittest.mock import AsyncMock

    from tests.support.ssh_keys import host_key as fresh_host_key

    from cloud_agent.application.integrations.ssh_servers import generate_key_pair, ssh_key_cipher

    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "ssh-claim-encryption-key")
    _public, private = generate_key_pair("cloud-agent:gpu-3f9c2a1e")
    server = {
        "id": "3f9c2a1e-0000-4000-8000-000000000001",
        "name": "gpu",
        "description": "",
        "pinned_ipv4": "93.184.216.34",
        "port": 22,
        "username": "ubuntu",
        "host_key_type": "ssh-ed25519",
        "host_key": fresh_host_key(),
        "private_key_ciphertext": ssh_key_cipher().encrypt(private),
    }
    forks = [
        {"thread_id": f"athr_fork_{index:03d}", "slot_id": None, "servers": []}
        for index in range(128)
    ]
    store = _ClaimStore()
    store.ssh_group_state = AsyncMock(
        return_value={
            "revision": 9,
            "sandbox_id": "asbx_1",
            "members": [{"thread_id": "athr_1", "slot_id": 2, "servers": [server]}, *forks],
        }
    )
    body = {"worker_id": "w1", "attestation": {"runner_capabilities": []}}
    async with AsyncClient(
        transport=ASGITransport(app=_app(store)), base_url="http://test"
    ) as client:
        response = await client.post("/v1/agent/worker/claim", json=body)

    assert response.status_code == 200, response.text
    assert store.released == []
    access = response.json()["ssh_access"]
    assert [(member["thread_id"], member["slot_id"]) for member in access["members"]] == [
        ("athr_1", 2)
    ]
    assert access["members"][0]["servers"][0]["private_key"] == private
    assert private not in response.json()["task_prompt"]

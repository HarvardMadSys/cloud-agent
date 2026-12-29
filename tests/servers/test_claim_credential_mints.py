"""The claim asks GitHub for one token: the runner's read-only clone token."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient, Response
from tests.servers.test_worker_claim import _ATTEMPT, _JOB, _app, _ClaimStore

from cloud_agent.api.deps import get_agent_app_credentials
from cloud_agent.application.claim_credentials import mint_clone_token
from cloud_agent.source_control.github_app import (
    AppNotInstalled,
    GitHubAppError,
    InstallationRefused,
)
from cloud_agent.source_control.github_refusals import Withheld

pytestmark = pytest.mark.asyncio

_GITHUB_ERROR = (503, "Could not mint a repository credential for this job")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "claim-test-secret")
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    monkeypatch.setenv(
        "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "claim-test-connection-encryption-key"
    )


class _GitHub:
    """The App's token minter: ``ok`` mints, ``missing`` is no installation, ``error`` fails."""

    def __init__(self, answer: str = "ok") -> None:
        self.answer = answer
        self.asked: list[dict[str, Any]] = []

    async def token_for(self, repo: str, **kwargs: Any) -> str:
        self.asked.append(kwargs)
        if self.answer == "missing":
            raise AppNotInstalled(f"no App installation covers {repo}", status=404)
        if self.answer == "error":
            raise TimeoutError("api.github.com timed out")
        return "ghs_clone"


async def _claim(store: _ClaimStore, github: Any) -> Response:
    app = _app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: github
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(
            "/v1/agent/worker/claim", json={"worker_id": "w1", "attestation": {}}
        )


@pytest.mark.parametrize("answer", ["ok", "missing", "error"])
async def test_the_claim_mints_only_a_read_only_clone_token(answer):
    store = _ClaimStore()
    github = _GitHub(answer)

    response = await _claim(store, github)

    assert github.asked == [{"permissions": {"contents": "read"}}]
    assert store.failed == []
    if answer == "error":
        body = response.json()["detail"]["error"]["message"]
        assert response.status_code == _GITHUB_ERROR[0]
        assert body.startswith(_GITHUB_ERROR[1])
        assert store.released == [(_JOB, _ATTEMPT)]
        assert store.retry_delays == [30]
        return
    assert response.status_code == 200, response.text
    assert store.released == []
    assert response.json()["clone_token"] == ("ghs_clone" if answer == "ok" else None)
    assert "github_token" not in response.json(), "no GitHub token reaches a sandbox"


async def test_a_refusal_that_waiting_does_not_end_ends_the_turn_and_says_why():
    """The claim went back to the queue every 30 seconds for as long as the App was suspended."""

    class Suspended:
        async def token_for(self, repo: str, **_kwargs: Any) -> str:
            withheld = Withheld("app_suspended")
            raise InstallationRefused(repo, GitHubAppError("", status=403, withheld=withheld))

    store = _ClaimStore()
    response = await _claim(store, Suspended())

    assert response.status_code == 403
    assert response.json()["detail"]["error"]["type"] == "repo_not_allowed"
    assert store.released == []
    assert store.failed == [_JOB]
    said = response.json()["detail"]["error"]["message"]
    assert "The GitHub App is suspended for 'owner'" in said


async def test_a_workspace_without_a_repository_asks_github_nothing():
    github = _GitHub()
    claim = {"id": _JOB, "attempt_id": _ATTEMPT, "repo": None, "thread_id": "athr_1"}
    assert await mint_clone_token(_ClaimStore(), claim, app_credentials=github) is None
    assert github.asked == []

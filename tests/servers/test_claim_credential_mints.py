"""The claim asks GitHub for one token: the runner's read-only clone token."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient, Response
from tests.servers.test_worker_claim import _ATTEMPT, _JOB, _app, _ClaimStore

from cloud_agent.api.deps import get_agent_app_credentials
from cloud_agent.application.turns.claim_credentials import (
    mint_clone_token,
    mint_repository_clone_tokens,
)
from cloud_agent.domain.errors import Unavailable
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


# -- a Named Project's repositories ----------------------------------------------------

_REPOSITORIES = [f"owner/repo-{number}" for number in range(12)]
_PROJECT_CLAIM: dict[str, Any] = {
    "id": _JOB,
    "attempt_id": _ATTEMPT,
    "lease_generation": 1,
    "thread_repositories": [{"repo": repo} for repo in _REPOSITORIES],
}


class _HandBacks:
    """The store of a claim, counting how often it went back to the queue."""

    def __init__(self) -> None:
        self.released: list[dict[str, Any]] = []
        self.attempt_commands = self

    async def release_claim(self, **fence: Any) -> None:
        self.released.append(fence)


async def test_a_projects_tokens_are_minted_a_few_at_once_and_answered_in_order():
    minting = peak = 0
    asked: list[tuple[str, Any]] = []

    class GitHub:
        async def token_for(self, repo: str, *, permissions: Any) -> str:
            nonlocal minting, peak
            asked.append((repo, permissions))
            number = _REPOSITORIES.index(repo)
            minting += 1
            peak = max(peak, minting)
            # The later of each five answers first.
            await asyncio.sleep(0.002 * (5 - number % 5))
            minting -= 1
            if number == 3:
                raise AppNotInstalled(f"no App installation covers {repo}", status=404)
            return f"ghs_{number}"

    commands = _HandBacks()
    tokens = await mint_repository_clone_tokens(commands, _PROJECT_CLAIM, app_credentials=GitHub())

    assert list(tokens.items()) == [
        (repo, None if number == 3 else f"ghs_{number}")
        for number, repo in enumerate(_REPOSITORIES)
    ]
    # One read-only token per repository.
    assert sorted(asked) == sorted((repo, {"contents": "read"}) for repo in _REPOSITORIES)
    assert 1 < peak <= 5
    assert commands.released == []


class _FailsTogether:
    """Every mint fails in one pass of the loop: ``refused`` for good, the others for now."""

    def __init__(self, refused: str | None = None) -> None:
        self.refused = refused
        self.failed = 0

    async def token_for(self, repo: str, **_kwargs: Any) -> str:
        await asyncio.sleep(0)
        self.failed += 1
        if repo == self.refused:
            withheld = Withheld("app_suspended")
            raise InstallationRefused(repo, GitHubAppError("", status=403, withheld=withheld))
        raise TimeoutError("api.github.com timed out")


async def test_a_refusal_beside_passing_errors_is_the_one_told():
    commands, github = _HandBacks(), _FailsTogether(refused=_REPOSITORIES[2])

    with pytest.raises(InstallationRefused) as refused:
        await mint_repository_clone_tokens(commands, _PROJECT_CLAIM, app_credentials=github)

    assert "'owner'" in str(refused.value)
    assert github.failed > 1
    assert commands.released == [], "a retry would only meet the refusal again"


async def test_many_passing_errors_hand_the_claim_back_once():
    commands, github = _HandBacks(), _FailsTogether()

    with pytest.raises(Unavailable) as unavailable:
        await mint_repository_clone_tokens(commands, _PROJECT_CLAIM, app_credentials=github)

    assert unavailable.value.type == "credential_unavailable"
    assert isinstance(unavailable.value.__cause__, TimeoutError)
    assert github.failed > 1
    assert commands.released == [{"job_id": _JOB, "attempt_id": _ATTEMPT, "lease_generation": 1}]


async def test_a_deadline_that_passes_after_a_failed_mint_is_kept():
    """Python 3.12's task group forgets one while it cancels, and the hand-back had no limit."""
    asked: list[str] = []
    failed = asyncio.Event()

    class GitHub:
        async def token_for(self, repo: str, **_kwargs: Any) -> str:
            asked.append(repo)
            if repo == _REPOSITORIES[0]:
                await asyncio.sleep(0)  # The others begin.
                failed.set()
                raise TimeoutError("api.github.com timed out")
            try:
                await asyncio.Event().wait()
            finally:
                # Its connection takes a moment to close.
                await asyncio.sleep(0.01)
            raise AssertionError("it never ends by itself")

    commands = _HandBacks()
    claim = asyncio.create_task(
        mint_repository_clone_tokens(commands, _PROJECT_CLAIM, app_credentials=GitHub())
    )
    await failed.wait()
    for _ in range(5):
        await asyncio.sleep(0)
    claim.cancel()

    with pytest.raises(asyncio.CancelledError):
        await claim
    assert commands.released == [], "whoever set the deadline hands the claim back"
    assert len(asked) == 5, "no mint starts after a failed one"

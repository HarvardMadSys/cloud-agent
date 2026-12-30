"""Importing a skill from a public repository that the GitHub App does not cover."""

from __future__ import annotations

import base64
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from cloud_agent.api import skills
from cloud_agent.source_control.github_app import GITHUB_API, AppConfig, GitHubAppCredentials
from cloud_agent.source_control.source_control import SourceControlError

_URL = "https://github.com/example/skills/blob/main/review/SKILL.md"
_DOCUMENT = "---\nname: Review\ndescription: Review changes\n---\nRead the diff."
_REPO = "/repos/example/skills"
_CONTENTS = f"{_REPO}/contents/review/SKILL.md"
_OWNER = "Bearer ghu_owner"


class _GitHub:
    """GitHub, with one repository and one skill in it."""

    def __init__(self, repository: httpx.Response) -> None:
        self.repository = repository
        self.asked: list[tuple[str, str, str | None]] = []
        self.transport = httpx.MockTransport(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        self.asked.append((url.host, url.path, request.headers.get("authorization")))
        if url.path == _REPO:
            return self.repository
        content = base64.b64encode(_DOCUMENT.encode()).decode()
        return httpx.Response(
            200,
            json={"type": "file", "encoding": "base64", "sha": "a" * 40, "content": content},
        )


class _Cipher:
    def decrypt(self, ciphertext: str) -> str:
        if ciphertext == "unreadable":
            raise SourceControlError("stored with another key")
        return ciphertext.removeprefix("sealed:")


async def _import(
    monkeypatch, github: _GitHub, *, stored: str | None = "sealed:ghu_owner", **config
) -> SimpleNamespace:
    """Preview the skill as a user whose App installations do not cover its repository."""
    account = {
        "access_token_ciphertext": stored,
        "access_expires_at": None,
        "connected_to": GITHUB_API,
    }
    store = SimpleNamespace(
        list_repo_grants=AsyncMock(return_value=[]),
        get_github_account=AsyncMock(return_value=account),
        clear_github_tokens=AsyncMock(),
    )
    monkeypatch.setattr(
        skills,
        "fetch_github_skill",
        partial(skills.fetch_github_skill, transport=github.transport),
    )
    async with httpx.AsyncClient(transport=github.transport) as client:
        credentials = GitHubAppCredentials(
            AppConfig(app_id="1", private_key="unused", **config), client=client
        )
        monkeypatch.setattr(GitHubAppCredentials, "cipher", _Cipher())
        preview = await skills._github_preview(
            _URL,
            user_id="owner",
            store=SimpleNamespace(source_control=store),
            credentials=credentials,
        )
    assert preview["instructions"] == "Read the diff."
    return store


async def test_a_public_skill_is_read_on_the_users_own_allowance(monkeypatch):
    """Without a credential, GitHub counts it for every user of the deployment together."""
    github = _GitHub(httpx.Response(200, json={"private": False}))
    await _import(monkeypatch, github)
    assert github.asked == [
        ("api.github.com", _REPO, _OWNER),
        ("api.github.com", _CONTENTS, _OWNER),
    ]


@pytest.mark.parametrize(
    "repository",
    [
        httpx.Response(200, json={"private": True}),
        httpx.Response(200, json={}),
        httpx.Response(200, json=[]),
        httpx.Response(200, content=b"<html>"),
        httpx.Response(301, headers={"location": "https://api.github.com/repositories/1"}),
        httpx.Response(403, json={"message": "Resource protected by organization SAML"}),
        httpx.Response(404, json={"message": "Not Found"}),
        httpx.Response(429),
        httpx.Response(503),
    ],
)
async def test_a_repository_not_known_to_be_public_is_read_as_nobody(monkeypatch, repository):
    github = _GitHub(repository)
    store = await _import(monkeypatch, github)
    assert github.asked[1:] == [("api.github.com", _CONTENTS, None)]
    store.clear_github_tokens.assert_not_awaited()


async def test_a_refused_token_is_forgotten_and_the_skill_still_read(monkeypatch):
    github = _GitHub(httpx.Response(401, json={"message": "Bad credentials"}))
    store = await _import(monkeypatch, github)
    assert github.asked[1:] == [("api.github.com", _CONTENTS, None)]
    store.clear_github_tokens.assert_awaited_once_with(
        user_id="owner", access_token_ciphertext="sealed:ghu_owner"
    )


@pytest.mark.parametrize("stored", [None, "unreadable"])
async def test_a_user_without_a_readable_token_reads_as_nobody(monkeypatch, stored):
    github = _GitHub(httpx.Response(200, json={"private": False}))
    await _import(monkeypatch, github, stored=stored)
    assert github.asked == [("api.github.com", _CONTENTS, None)]


async def test_a_token_of_another_github_server_never_goes_to_github_com(monkeypatch):
    github = _GitHub(httpx.Response(200, json={"private": False}))
    await _import(monkeypatch, github, api_base="https://github.example/api/v3")
    assert github.asked == [("api.github.com", _CONTENTS, None)]

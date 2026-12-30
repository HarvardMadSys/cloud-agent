"""Read bounded repository facts for preparation tests and script suggestions."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

import httpx

from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.source_control.github_app import (
    AppNotInstalled,
    GitHubAppError,
    InstallationRefused,
)
from cloud_agent_shared.environment import EnvironmentInputError

_COMMIT_SHA = re.compile(r"[0-9a-f]{40}")
#: GitHub's answers for a ref that names no commit, 409 being an empty repository's.
_NO_SUCH_COMMIT = frozenset({404, 409, 422})


async def read_repository_token(repo: str, credentials: Any) -> str | None:
    """Keep source access read-only and permit anonymous public repositories."""
    if credentials is None:
        return None
    try:
        return await credentials.token_for(repo, permissions={"contents": "read"})
    except AppNotInstalled:
        return None
    except InstallationRefused as exc:
        raise Refused("forbidden", "repo_not_allowed", str(exc)) from None
    except GitHubAppError:
        raise Unavailable(None, "Repository credentials are temporarily unavailable") from None


class _Refused(Exception):
    """GitHub answered a metadata read with an error or a redirect."""

    def __init__(self, status: int) -> None:
        super().__init__(f"GitHub answered {status}")
        self.status = status


def _unavailable() -> Unavailable:
    return Unavailable(None, "Repository metadata is unavailable; retry after checking access")


async def _read(repo: str, suffix: str, credentials: Any, *, accept: str) -> bytes:
    """GitHub's whole answer, up to 2 MiB; raises :class:`_Refused` for one not a success."""
    from cloud_agent.domain.source_control import github_api_url_is_usable
    from cloud_agent.settings import text_setting
    from cloud_agent.source_control.github_app import GITHUB_API

    api_base = text_setting("github_api_url") or GITHUB_API
    if not github_api_url_is_usable(api_base):
        # Checked before a repository token is read for it; the App refuses this URL too.
        raise Unavailable(None, "Repository metadata is unavailable; check the GitHub API address")
    api_base = api_base.rstrip("/")
    headers = {"Accept": accept}
    token = await read_repository_token(repo, credentials)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with (
            outbound_client(
                AddressPolicy.CODE_NAMED, timeout=15, verify=shared_tls_context()
            ) as client,
            client.stream("GET", f"{api_base}/repos/{repo}{suffix}", headers=headers) as response,
        ):
            if not response.is_success:
                raise _Refused(response.status_code)
            content = bytearray()
            async for chunk in response.aiter_bytes():
                if len(content) + len(chunk) > 2 * 1024 * 1024:
                    raise EnvironmentInputError("Repository metadata exceeds size limit")
                content.extend(chunk)
            return bytes(content)
    except httpx.HTTPError:
        raise _unavailable() from None


async def _get(repo: str, suffix: str, credentials: Any) -> dict[str, Any]:
    """One JSON object about the repository."""
    try:
        result = json.loads(
            await _read(repo, suffix, credentials, accept="application/vnd.github+json")
        )
    except EnvironmentInputError:
        raise
    except (_Refused, ValueError):
        raise _unavailable() from None
    if not isinstance(result, dict):
        raise _unavailable()
    return result


async def resolve_test_commit(repo: str, ref: str | None, credentials: Any) -> str:
    """Pin the selected or default branch without exposing credentials."""
    if not ref:
        ref = str((await _get(repo, "", credentials)).get("default_branch") or "")
    if not ref:
        raise EnvironmentInputError("Repository has no default branch")
    try:
        # The hash alone: the JSON answer also holds the commit's patches.
        answer = await _read(
            repo,
            f"/commits/{quote(ref, safe='')}",
            credentials,
            accept="application/vnd.github.sha",
        )
    except _Refused as refused:
        if refused.status not in _NO_SUCH_COMMIT:
            raise _unavailable() from None
        message = (
            f"GitHub shows no commit for {ref!r} in {repo}. Check the branch name, and that the "
            "repository is not empty."
        )
        if refused.status == 404:
            # Also its answer for a repository that it does not show to the one who asks.
            message += " If the repository is private, check that the GitHub App has access to it."
        raise EnvironmentInputError(message) from None
    sha = answer.decode("ascii", "replace").strip()
    if not _COMMIT_SHA.fullmatch(sha):
        raise EnvironmentInputError("Repository ref does not identify a commit")
    return sha


async def script_suggestions(repo: str, ref: str | None, credentials: Any) -> dict[str, Any]:
    """Suggest only commands backed by top-level lockfiles the user can review."""
    sha = await resolve_test_commit(repo, ref, credentials)
    tree = await _get(repo, f"/git/trees/{sha}", credentials)
    paths = {str(item.get("path")) for item in tree.get("tree", []) if item.get("type") == "blob"}
    suggestions = []
    for lock, command in (
        ("package-lock.json", "npm ci"),
        ("pnpm-lock.yaml", "corepack pnpm install --frozen-lockfile"),
        ("yarn.lock", "corepack yarn install --immutable"),
        ("uv.lock", "uv sync --frozen"),
        ("poetry.lock", "poetry install --sync"),
        ("Cargo.lock", "cargo fetch --locked"),
        ("go.sum", "go mod download"),
    ):
        if lock in paths:
            suggestions.append({"file": lock, "script": command})
    return {"commit": sha, "suggestions": suggestions}

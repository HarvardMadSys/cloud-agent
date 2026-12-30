"""Tests for multi-repo Named Project checkout, prompt manifest, Claude env, and GitHub Relay."""

from __future__ import annotations

import json
import subprocess
import tarfile
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.claims import CLAIM_DEFAULTS
from tests.support.services import use_services

from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.application.turns.prompt_injections import claim_prompt
from cloud_agent.relays.github import relay as github_relay
from cloud_agent.relays.github.limits import GitHubLimits
from cloud_agent.relays.github.records import PullRequestRecords
from cloud_agent.source_control import github_user_token
from cloud_agent.source_control.github_relay_policy import (
    API_HOST,
    WEB_HOST,
    Outcome,
    decide,
)
from cloud_agent.tokens import mint_residency_github_token
from cloud_agent.workers.process_services import GitHubRelayServices
from cloud_agent_host import source_preparation
from cloud_agent_host.claimed_job import ClaimedJob, ClaimedRepository
from cloud_agent_host.cli_connection import MessagesBaseUrl
from cloud_agent_host.container.sandbox_files import (
    SHARED_WORKSPACE_PERMISSIONS_SCRIPT,
)
from cloud_agent_host.github_relay_env import residency_github_launch
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.launch.github_relay import GitHubRelayFacet
from cloud_agent_host.platform_instructions import platform_instructions
from cloud_agent_host.runtimes.claude.adapter import ClaudeCodeRuntime
from cloud_agent_host.source_preparation import (
    CheckoutTooLarge,
    GitSourcePrefetch,
    RepositoryNotFetched,
    SourceRequest,
)
from cloud_agent_shared.errors import SourceRefused
from cloud_agent_shared.git.branches import branch_name_for

if TYPE_CHECKING:
    from pathlib import Path


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        },
    ).stdout.strip()


def _create_bare_origin(root: Path, slug: str, files: dict[str, bytes]) -> tuple[Path, str]:
    work = root / "seed" / slug.replace("/", "__")
    bare = root / "origins" / f"{slug}.git"
    work.mkdir(parents=True, exist_ok=True)
    bare.parent.mkdir(parents=True, exist_ok=True)
    _git("init", "-b", "main", cwd=work)
    for rel, data in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    _git("add", ".", cwd=work)
    _git("commit", "-m", "initial", cwd=work)
    sha = _git("rev-parse", "HEAD", cwd=work)
    _git("clone", "--bare", str(work), str(bare), cwd=root)
    return bare, sha


def test_github_relay_policy_decides_across_multi_repo_session_set() -> None:
    repos = ("Org-A/api", "Org-B/web")

    # Both bound repositories receive CREDENTIAL for smart HTTP, LFS, and REST allowlist.
    for slug, canonical in (("org-a/api", "Org-A/api"), ("ORG-B/WEB", "Org-B/web")):
        smart = decide(
            host=WEB_HOST,
            method="GET",
            path=f"/{slug}.git/info/refs",
            query="service=git-upload-pack",
            session_repos=repos,
        )
        assert smart.outcome is Outcome.CREDENTIAL
        assert smart.repo == canonical

        push = decide(
            host=WEB_HOST,
            method="POST",
            path=f"/{slug}.git/git-receive-pack",
            query="",
            session_repos=repos,
        )
        assert push.outcome is Outcome.CREDENTIAL
        assert push.inspect_push is True
        assert push.repo == canonical

        lfs = decide(
            host=WEB_HOST,
            method="POST",
            path=f"/{slug}.git/info/lfs/objects/batch",
            query="",
            session_repos=repos,
        )
        assert lfs.outcome is Outcome.CREDENTIAL
        assert lfs.inspect_lfs is True
        assert lfs.repo == canonical

        pr_create = decide(
            host=API_HOST,
            method="POST",
            path=f"/repos/{slug}/pulls",
            query="",
            session_repos=repos,
        )
        assert pr_create.outcome is Outcome.CREDENTIAL
        assert pr_create.records_pull_request is True
        assert pr_create.repo == canonical

        # Denied reads (hooks/secrets) remain REFUSE on every bound repo.
        hooks = decide(
            host=API_HOST,
            method="GET",
            path=f"/repos/{slug}/hooks",
            query="",
            session_repos=repos,
        )
        assert hooks.outcome is Outcome.REFUSE

    # Unbound third repository degrades to ANONYMOUS.
    unbound = decide(
        host=API_HOST,
        method="GET",
        path="/repos/org-c/other/pulls",
        query="",
        session_repos=repos,
    )
    assert unbound.outcome is Outcome.ANONYMOUS

    # GraphQL remains REFUSE.
    graphql = decide(
        host=API_HOST,
        method="POST",
        path="/graphql",
        query="",
        session_repos=repos,
    )
    assert graphql.outcome is Outcome.REFUSE


@pytest.mark.asyncio
async def test_github_relay_records_pull_requests_across_multiple_bound_repositories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "multi-repo-relay-secret")
    monkeypatch.setattr(github_relay, "_token_accepted", {})

    recorded_prs: list[dict[str, Any]] = []

    class _MultiRepoRelayStore:
        class github_relay:
            @staticmethod
            async def resolve_github_caller(*, thread_id: str, residency_generation: int):
                assert (thread_id, residency_generation) == ("athr_multi", 1)
                return {
                    "job_id": "ajob_multi",
                    "attempt_id": 1,
                    "thread_id": thread_id,
                    "user_id": "user_1",
                    "repo": None,
                    "repos": ("org-a/api", "org-b/web"),
                }

            @staticmethod
            async def record_pull_request(**row: Any) -> None:
                recorded_prs.append(row)

        class source_control:
            @staticmethod
            async def get_github_account(*, user_id: str):
                del user_id
                return {
                    "access_token_ciphertext": "ct",
                    "connected_to": "https://api.github.com",
                    "access_expires_at": datetime.now(UTC) + timedelta(hours=1),
                }

    monkeypatch.setattr(
        github_relay,
        "user_access_token",
        lambda *_a, **_kw: _async_return(
            github_user_token.LiveUserToken(value="ghu_multi_owner", ciphertext="ct")
        ),
    )

    seen_auth: list[tuple[str, str | None]] = []

    def _mock_github(request: httpx.Request) -> httpx.Response:
        seen_auth.append((request.url.path, request.headers.get("authorization")))
        if request.method == "POST" and request.url.path == "/repos/org-a/api/pulls":
            return httpx.Response(
                201,
                json={
                    "number": 11,
                    "html_url": "https://github.com/org-a/api/pull/11",
                    "head": {"ref": "agent/athr_multi"},
                    "base": {"ref": "main"},
                    "draft": False,
                },
            )
        if request.method == "POST" and request.url.path == "/repos/org-b/web/pulls":
            return httpx.Response(
                201,
                json={
                    "number": 22,
                    "html_url": "https://github.com/org-b/web/pull/22",
                    "head": {"ref": "agent/athr_multi"},
                    "base": {"ref": "main"},
                    "draft": True,
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            stream=httpx.ByteStream(b'{"ok":true}'),
        )

    upstream = github_relay.relay_client(httpx.MockTransport(_mock_github))
    app = FastAPI()
    app.include_router(github_relay.router)
    use_services(app, GitHubRelayServices, upstream=upstream)
    app.dependency_overrides[get_storage] = _MultiRepoRelayStore
    app.dependency_overrides[get_agent_app_credentials] = lambda: object()
    app.dependency_overrides[github_relay.get_limits] = GitHubLimits
    app.dependency_overrides[github_relay.get_records] = PullRequestRecords

    token = mint_residency_github_token(thread_id="athr_multi", residency_generation=1)
    headers = {"Authorization": f"Bearer {token}", "Host": API_HOST}

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url=f"https://{API_HOST}"
        ) as client:
            r1 = await client.post(
                "/repos/org-a/api/pulls",
                headers=headers,
                content=json.dumps({"title": "API PR", "head": "agent/athr_multi", "base": "main"}),
            )
            assert r1.status_code == 201, r1.text

            r2 = await client.post(
                "/repos/org-b/web/pulls",
                headers=headers,
                content=json.dumps(
                    {"title": "Web PR", "head": "agent/athr_multi", "base": "main", "draft": True}
                ),
            )
            assert r2.status_code == 201, r2.text

            # Cross-fork head in PR body is still refused!
            cross = await client.post(
                "/repos/org-a/api/pulls",
                headers=headers,
                content=json.dumps(
                    {"title": "Cross", "head": "evil-fork:agent/athr_multi", "base": "main"}
                ),
            )
            assert cross.status_code == 403

            # Unbound repo is forwarded anonymously without owner token.
            r3 = await client.get("/repos/org-c/public/pulls", headers=headers)
            assert r3.status_code == 200
    finally:
        await upstream.aclose()

    assert [(p["repo"], p["number"], p["draft"]) for p in recorded_prs] == [
        ("org-a/api", 11, False),
        ("org-b/web", 22, True),
    ]
    assert ("/repos/org-a/api/pulls", "Bearer ghu_multi_owner") in seen_auth
    assert ("/repos/org-b/web/pulls", "Bearer ghu_multi_owner") in seen_auth
    assert ("/repos/org-c/public/pulls", None) in seen_auth


async def _async_return(value: Any) -> Any:
    return value


def test_multi_repo_prefetch_checkout_archive_and_cumulative_byte_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bare_a, sha_a = _create_bare_origin(
        tmp_path, "org-a/api", {"README.md": b"api service\n", "payload.bin": b"x" * 2048}
    )
    _bare_b, sha_b = _create_bare_origin(
        tmp_path, "org-b/api", {"README.md": b"partner api\n", "payload.bin": b"y" * 2048}
    )
    monkeypatch.setattr(
        source_preparation,
        "repo_clone_base_url",
        lambda **_kw: f"file://{tmp_path / 'origins'}",
    )

    request = SourceRequest(
        repo=None,
        base_sha=None,
        thread_id="athr_proj_01",
        repositories=(
            ClaimedRepository(repo="org-a/api", mount_path="org-a__api"),
            ClaimedRepository(repo="org-b/api", mount_path="org-b__api"),
        ),
    )
    unpack_dir = tmp_path / "unpacked"
    unpack_dir.mkdir()

    class _ImportReceiver:
        @staticmethod
        def import_archive(_spec: Any, _dest: str, archive: Any) -> None:
            with tarfile.open(fileobj=archive, mode="r:") as tar:
                tar.extractall(unpack_dir, filter="data")

    prefetch = GitSourcePrefetch(request, uid=1000, gid=1000, max_bytes=10 * 1024 * 1024)
    try:
        manifest_digest = prefetch.import_into(_ImportReceiver(), None)  # type: ignore[arg-type]
        assert len(manifest_digest) == 64
        assert prefetch.repository_bases == {
            "org-a/api": sha_a,
            "org-b/api": sha_b,
        }
    finally:
        prefetch.discard()

    expected_branch = branch_name_for("athr_proj_01")
    assert not (unpack_dir / ".git").exists()
    assert (unpack_dir / "org-a__api" / "README.md").read_bytes() == b"api service\n"
    assert (unpack_dir / "org-b__api" / "README.md").read_bytes() == b"partner api\n"
    assert (
        _git("rev-parse", "--abbrev-ref", "HEAD", cwd=unpack_dir / "org-a__api") == expected_branch
    )
    assert (
        _git("rev-parse", "--abbrev-ref", "HEAD", cwd=unpack_dir / "org-b__api") == expected_branch
    )

    # Verify the multi-repo git sharedRepository loop sets core.sharedRepository=group on every subdirectory!
    git_loop = SHARED_WORKSPACE_PERMISSIONS_SCRIPT.split(";", 2)[2].replace(
        "/workspace", str(unpack_dir)
    )
    subprocess.run(["/bin/sh", "-c", f"set -eu; {git_loop}"], check=True)
    assert (
        _git("config", "--get", "core.sharedRepository", cwd=unpack_dir / "org-a__api") == "group"
    )
    assert (
        _git("config", "--get", "core.sharedRepository", cwd=unpack_dir / "org-b__api") == "group"
    )

    # Cumulative byte limit rejects when combined repositories exceed max_bytes.
    first_repo_bytes = sum(
        p.lstat().st_size for p in (unpack_dir / "org-a__api").rglob("*") if not p.is_dir()
    )
    tight = (first_repo_bytes + 512) / (1 << 20)
    tight_prefetch = GitSourcePrefetch(
        request, uid=1000, gid=1000, max_bytes=first_repo_bytes + 512
    )
    try:
        with pytest.raises(
            CheckoutTooLarge,
            match=rf"exceeds this host's {tight:g} MiB retained import size limit, .*org-b/api",
        ):
            tight_prefetch.import_into(_ImportReceiver(), None)  # type: ignore[arg-type]
    finally:
        tight_prefetch.discard()


def test_a_projects_archive_over_the_limit_says_that_the_repositories_share_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each checkout fits, and the archive, with its headers, is over the limit."""
    for repo in ("org-a/api", "org-a/web"):
        files = {f"{number}.txt": b"%d" % number for number in range(200)}
        _create_bare_origin(tmp_path, repo, files)
    monkeypatch.setattr(
        source_preparation,
        "repo_clone_base_url",
        lambda **_kw: f"file://{tmp_path / 'origins'}",
    )
    request = SourceRequest(
        repo=None,
        base_sha=None,
        thread_id="athr_proj_01",
        repositories=(
            ClaimedRepository(repo="org-a/api", mount_path="api"),
            ClaimedRepository(repo="org-a/web", mount_path="web"),
        ),
    )
    checked_out: list[int] = []
    real = source_preparation._directory_bytes
    monkeypatch.setattr(
        source_preparation,
        "_directory_bytes",
        lambda path: checked_out.append(real(path)) or checked_out[-1],
    )
    for max_bytes in (10 * 1024 * 1024, 0):
        prefetch = GitSourcePrefetch(
            request, uid=1000, gid=1000, max_bytes=max_bytes or sum(checked_out) + 4096
        )
        try:
            if max_bytes:
                prefetch.base_sha()  # measures the two checkouts
                continue
            with pytest.raises(
                SourceRefused,
                match=r"^source archive exceeds this host's .+ retained import size limit, "
                r"which the project's repositories share$",
            ):
                prefetch.import_into(None, None)  # type: ignore[arg-type]
        finally:
            prefetch.discard()


def test_a_project_with_an_empty_repository_says_which_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create_bare_origin(tmp_path, "org-a/api", {"README.md": b"api service\n"})
    _git("init", "--bare", str(tmp_path / "origins" / "org-a" / "new.git"), cwd=tmp_path)
    monkeypatch.setattr(
        source_preparation,
        "repo_clone_base_url",
        lambda **_kw: f"file://{tmp_path / 'origins'}",
    )
    request = SourceRequest(
        repo=None,
        base_sha=None,
        thread_id="athr_proj_01",
        repositories=(
            ClaimedRepository(repo="org-a/api", mount_path="api"),
            ClaimedRepository(repo="org-a/new", mount_path="new"),
        ),
    )

    prefetch = GitSourcePrefetch(request, uid=1000, gid=1000, max_bytes=10 * 1024 * 1024)
    try:
        with pytest.raises(RepositoryNotFetched, match=r"org-a/new@HEAD: .* has no commit yet"):
            prefetch.import_into(None, None)  # type: ignore[arg-type]
    finally:
        prefetch.discard()


def test_workspace_manifest_claude_env_claimed_job_and_platform_instructions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. Workspace Manifest prompt injection
    wrapped, injections = claim_prompt(
        "Update protobuf schema and web client",
        attachments=None,
        memories=None,
        skills=None,
        ssh_servers=[],
        goal=None,
        project_name="Checkout Stack",
        repositories=[
            {"repo": "org-a/api", "mount_path": "api"},
            {"repo": "org-a/web", "mount_path": "web"},
        ],
        branch_thread_id="athr_manifest",
    )
    assert "<workspace_manifest>" in wrapped
    assert "`/workspace/api/` -> `org-a/api`" in wrapped
    assert "`/workspace/web/` -> `org-a/web`" in wrapped
    assert any(
        item["producer"] == "workspace_manifest"
        and item["items"] == 2
        and item["names"] == ["org-a/api", "org-a/web"]
        for item in injections
    )

    # 2. ClaimedJob parses per-repo entries and keeps clone_token out of repr
    claimed = ClaimedJob.from_response(
        {
            **CLAIM_DEFAULTS,
            "job_id": "ajob_p1",
            "thread_id": "athr_p1",
            "attempt_id": 1,
            "attempt_no": 1,
            "repo": None,
            "base_sha": None,
            "repositories": [
                {
                    "repo": "org-a/api",
                    "mount_path": "api",
                    "base_sha": None,
                    "clone_token": "ghs_secret_clone_tok_1",
                }
            ],
            "task_prompt": wrapped,
            "runtime": "claude-code",
            "model": "claude-sonnet-4-5",
            "worker_token": "ajt.x.y",
        }
    )
    assert len(claimed.repositories) == 1
    assert claimed.repositories[0].clone_token == "ghs_secret_clone_tok_1"
    assert "ghs_secret_clone_tok_1" not in repr(claimed)

    # 3. Claude Code sets CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1
    _argv, claude_env = ClaudeCodeRuntime().prepare_live(
        workdir="/workspace",
        model="claude-sonnet-4-5",
        model_base_url=MessagesBaseUrl("https://api.anthropic.com"),
        credential="sk-ant-test",
        config_dir="/agent-state/claude",
    )
    assert claude_env["CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"] == "1"

    # 4. Residency launch + GitHubRelayFacet + platform_instructions for multi-repo project
    ca_file = tmp_path / "relay-ca.pem"
    ca_file.write_text("-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n")
    monkeypatch.setenv("AGENT_SANDBOX_GITHUB_RELAY_CA_FILE", str(ca_file))

    gh_launch = residency_github_launch(
        None,
        {
            "github_credential": "agh.placeholder",
            "git_author_name": "Alice",
            "git_author_email": "1+alice@users.noreply.github.com",
            "git_coauthor": "Cloud Agent <agent@example.com>",
        },
        has_repositories=True,
    )
    assert gh_launch["github_credential"] == "agh.placeholder"

    facet = GitHubRelayFacet(
        credential="agh.placeholder",
        repo="",
        repositories=(("api", "org-a/api"), ("web", "org-a/web")),
        author_name="Alice",
        author_email="1+alice@users.noreply.github.com",
        coauthor="",
    )
    facet_env = facet.env()
    assert facet_env["GH_TOKEN"] == "agh.placeholder"
    assert "GH_REPO" not in facet_env

    launch = ResidentLaunch(
        thread_id="athr_p1",
        runtime_id="claude-code",
        runtime_version=None,
        native_session_id=None,
        model="claude-sonnet-4-5",
        reasoning_effort=None,
        credential="sk-test",
        github_credential="agh.placeholder",
        github_repo="",
        github_repositories=(("api", "org-a/api"), ("web", "org-a/web")),
        inference_base_url="https://api.anthropic.com",
        inference_protocol="anthropic_messages",
        inference_source="mconn_" + "0" * 32 + "@1",
    )
    instructions = platform_instructions(launch, coauthor_trailer=True)
    assert "`/workspace/api/` -> `org-a/api`" in instructions
    assert "`/workspace/web/` -> `org-a/web`" in instructions
    assert "repos/{owner}/{repo}/pulls" in instructions

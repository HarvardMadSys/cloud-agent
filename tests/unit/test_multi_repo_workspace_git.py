"""Real-git and API tests for multi-repository live workspace Git status, diff, and base file views."""

from __future__ import annotations

import base64
import subprocess
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from tests.support.fake_storage import _MCP_ENCRYPTION_KEY, FakeStorage
from tests.support.jobs import _attach_shared_workspace, _build_app
from tests.support.owners import on_connection, use_session_secret
from tests.support.process_backend import ProcessBackend

from cloud_agent.application.chat_workspace import ChatWorkspace
from cloud_agent.schemas.workspace import (
    AgentGitWorkspaceMetadataResponse,
    AgentGitWorkspaceResponse,
)
from cloud_agent_host.workspace_git import (
    GitMount,
    prefix_patch_paths,
    read_multi_base_file,
    run_git,
    run_multi_git,
    run_multi_git_metadata,
    validate_git_mount,
)

if TYPE_CHECKING:
    from pathlib import Path

_IDENTITY = {
    "GIT_AUTHOR_NAME": "Alice",
    "GIT_AUTHOR_EMAIL": "alice@example.com",
    "GIT_COMMITTER_NAME": "Alice",
    "GIT_COMMITTER_EMAIL": "alice@example.com",
    "GIT_AUTHOR_DATE": "1700000000 +0000",
    "GIT_COMMITTER_DATE": "1700000000 +0000",
}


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
            **_IDENTITY,
        },
    ).stdout.strip()


def _init_subrepo(
    parent: Path, mount: str, files: dict[str, str], branch: str = "agent/athr_1"
) -> tuple[Path, str]:
    repo_dir = parent / mount
    repo_dir.mkdir(parents=True)
    _git("init", "-q", "-b", branch, cwd=repo_dir)
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    _git("add", "-A", cwd=repo_dir)
    _git("commit", "-q", "-m", f"initial {mount}", cwd=repo_dir)
    return repo_dir, _git("rev-parse", "HEAD", cwd=repo_dir)


@pytest.fixture
def backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProcessBackend:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return ProcessBackend(acknowledged_unsafe=True)


def test_multi_repo_live_git_metadata_diff_revision_and_base_file(
    tmp_path: Path, backend: ProcessBackend
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    api_dir, sha_api = _init_subrepo(workspace, "api", {"README.md": "api v1\n"})
    web_dir, sha_web = _init_subrepo(workspace, "web", {"README.md": "web v1\n"})

    mounts = [
        GitMount(repo="org-a/api", mount_path="api", base_sha=sha_api),
        GitMount(repo="org-a/web", mount_path="web", base_sha=sha_web),
    ]

    clean_meta = run_multi_git_metadata(backend, workspace, mounts)
    assert clean_meta["available"] is True
    assert clean_meta["change_count"] == 0
    assert clean_meta["branch"] == "agent/athr_1"
    assert len(clean_meta["repositories"]) == 2
    rev0 = clean_meta["revision"]

    # Edit files in both repositories without committing (including diff-header-like lines inside hunk body!).
    (api_dir / "README.md").write_text("api v2\n--- a/literal_in_hunk\n+++ b/literal_in_hunk\n")
    (api_dir / "schema.proto").write_text('syntax = "proto3";\n')
    (web_dir / "README.md").write_text("web v2\n")

    dirty_meta = run_multi_git_metadata(backend, workspace, mounts)
    assert dirty_meta["revision"] != rev0
    assert dirty_meta["change_count"] == 3
    assert [(c["path"], c["repo"], c["mount_path"]) for c in dirty_meta["changes"]] == [
        ("api/README.md", "org-a/api", "api"),
        ("api/schema.proto", "org-a/api", "api"),
        ("web/README.md", "org-a/web", "web"),
    ]

    # changes_limit omits top-level change list when combined total exceeds limit.
    capped_meta = run_multi_git_metadata(backend, workspace, mounts, changes_limit=2)
    assert capped_meta["change_count"] == 3
    assert capped_meta["changes_omitted"] is True
    assert capped_meta["changes"] == []

    # Full live diff prefixes headers with <mount_path>/ while keeping hunk bodies intact.
    diff_view = run_multi_git(backend, workspace, mounts)
    assert diff_view["revision"] == dirty_meta["revision"]
    assert "diff --git a/api/README.md b/api/README.md" in diff_view["patch"]
    assert "--- a/api/README.md" in diff_view["patch"]
    assert "+++ b/api/README.md" in diff_view["patch"]
    assert "+--- a/literal_in_hunk\n" in diff_view["patch"]
    assert "++++ b/literal_in_hunk\n" in diff_view["patch"]
    assert "diff --git a/api/schema.proto b/api/schema.proto" in diff_view["patch"]
    assert "diff --git a/web/README.md b/web/README.md" in diff_view["patch"]
    assert [r["mount_path"] for r in diff_view["repositories"]] == ["api", "web"]
    assert "diff --git a/web/README.md" not in diff_view["repositories"][0]["patch"]
    assert "diff --git a/api/README.md" not in diff_view["repositories"][1]["patch"]

    # Commit inside web repo -> revision changes again and base-relative diff still reports web/README.md!
    _git("add", "README.md", cwd=web_dir)
    _git("commit", "-q", "-m", "update web readme", cwd=web_dir)
    committed_view = run_multi_git(backend, workspace, mounts)
    assert committed_view["revision"] != diff_view["revision"]
    assert "diff --git a/web/README.md b/web/README.md" in committed_view["patch"]
    assert any(
        c["subject"] == "update web readme" and c["repo"] == "org-a/web"
        for c in committed_view["commits"]
    )

    # Read base files from each sub-repository cleanly.
    base_api = read_multi_base_file(backend, workspace, mounts, "api/README.md", max_bytes=1024)
    assert base_api["path"] == "api/README.md"
    assert base64.b64decode(base_api["content_base64"]).decode() == "api v1\n"

    base_web = read_multi_base_file(backend, workspace, mounts, "web/README.md", max_bytes=1024)
    assert base_web["path"] == "web/README.md"
    assert base64.b64decode(base_web["content_base64"]).decode() == "web v1\n"

    with pytest.raises(HTTPException) as missing_mount:
        read_multi_base_file(backend, workspace, mounts, "unknown/README.md", max_bytes=1024)
    assert missing_mount.value.status_code == 404

    for unsafe in ("-flag", ".git", "../escape", "a/b"):
        with pytest.raises(HTTPException) as bad_mount:
            validate_git_mount(unsafe)
        assert bad_mount.value.status_code == 400


def test_prefix_patch_paths_handles_renames_and_quoted_paths() -> None:
    raw = (
        'diff --git "a/dir with space/old.txt" "b/dir with space/new.txt"\n'
        "similarity index 90%\n"
        'rename from "dir with space/old.txt"\n'
        'rename to "dir with space/new.txt"\n'
        '--- "a/dir with space/old.txt"\n'
        '+++ "b/dir with space/new.txt"\n'
        "@@ -1 +1 @@\n"
        "-old\n"
        "+new\n"
    )
    prefixed = prefix_patch_paths(raw, "web")
    assert 'diff --git "a/web/dir with space/old.txt" "b/web/dir with space/new.txt"' in prefixed
    assert 'rename from "web/dir with space/old.txt"' in prefixed
    assert 'rename to "web/dir with space/new.txt"' in prefixed
    assert '--- "a/web/dir with space/old.txt"' in prefixed
    assert '+++ "b/web/dir with space/new.txt"' in prefixed


def test_every_name_git_writes_in_a_diff_gets_its_folder(
    tmp_path: Path, backend: ProcessBackend
) -> None:
    kept = "".join(f"line {number}\n" for number in range(20))
    before = {"plain.txt": kept, "résumé.txt": kept + "x\n", "Plan b/n.txt": "1\n", "a.c": "a\n"}
    before |= {"x b/f.txt": kept + "y\n", "x b/é.txt": kept + "z\n"}
    repo, base = _init_subrepo(tmp_path, "web", before)
    # Git quotes only one of the two names of each of these.
    (repo / "plain.txt").rename(repo / "简历.txt")
    (repo / "résumé.txt").rename(repo / "resume.txt")
    (repo / "x b" / "f.txt").rename(repo / "g.txt")
    (repo / "x b" / "é.txt").rename(repo / "z b.txt")
    (repo / "Plan b" / "n.txt").write_text("2\n")
    (repo / "a.c").write_text("a\n\fdiff --git a/x b/y\n\u2028--- a/z\n")
    _git("add", "-A", cwd=repo)

    patch = run_multi_git(backend, tmp_path, [GitMount("org/web", "web", base)])["patch"]

    alone = run_git(backend, repo, base)["patch"]
    names = [line for line in patch.split("\n") if line.startswith(("diff --git", "rename "))]
    assert names == [
        "diff --git a/web/Plan b/n.txt b/web/Plan b/n.txt",
        "diff --git a/web/a.c b/web/a.c",
        "diff --git a/web/x b/f.txt b/web/g.txt",
        "rename from web/x b/f.txt",
        "rename to web/g.txt",
        'diff --git "a/web/r\\303\\251sum\\303\\251.txt" b/web/resume.txt',
        'rename from "web/r\\303\\251sum\\303\\251.txt"',
        "rename to web/resume.txt",
        'diff --git "a/web/x b/\\303\\251.txt" b/web/z b.txt',
        'rename from "web/x b/\\303\\251.txt"',
        "rename to web/z b.txt",
        'diff --git a/web/plain.txt "b/web/\\347\\256\\200\\345\\216\\206.txt"',
        "rename from web/plain.txt",
        'rename to "web/\\347\\256\\200\\345\\216\\206.txt"',
    ]
    assert patch.replace("/web/", "/").replace(" web/", " ").replace('"web/', '"') == alone


def test_workspace_git_routes_check_all_project_repo_entitlements_and_forward_mounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "api-test-secret")
    use_session_secret(monkeypatch)
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "org-a/api,org-b/web")
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _MCP_ENCRYPTION_KEY)

    store = FakeStorage()
    client = TestClient(_build_app(store))

    proj = client.post(
        "/v1/agent/named-projects",
        json={"name": "Pair", "repositories": [{"repo": "org-a/api"}, {"repo": "org-b/web"}]},
    ).json()
    job = client.post(
        "/v1/agent/jobs",
        json=on_connection({"project_id": proj["id"], "task_prompt": "Inspect diffs"}),
    ).json()
    _attach_shared_workspace(store, job["id"])

    captured_mounts: list[Any] = []

    class _StubManager:
        async def git_metadata(
            self,
            workspace_id: str,
            base_sha: str | None = None,
            changes_limit: int | None = None,
            *,
            mounts: Any = None,
        ) -> dict[str, Any]:
            del workspace_id, base_sha, changes_limit
            captured_mounts.append(mounts)
            return {
                "available": True,
                "revision": "a" * 64,
                "branch": "agent/athr",
                "changes": [
                    {"code": " M", "path": "api/main.py", "repo": "org-a/api", "mount_path": "api"}
                ],
                "change_count": 1,
                "repositories": [
                    {
                        "repo": "org-a/api",
                        "mount_path": "api",
                        "base_sha": None,
                        "revision": "b" * 64,
                        "branch": "agent/athr",
                        "changes": [
                            {
                                "code": " M",
                                "path": "api/main.py",
                                "repo": "org-a/api",
                                "mount_path": "api",
                            }
                        ],
                        "change_count": 1,
                    }
                ],
            }

        async def git(
            self, workspace_id: str, base_sha: str | None = None, *, mounts: Any = None
        ) -> dict[str, Any]:
            del workspace_id, base_sha
            captured_mounts.append(mounts)
            return {
                "available": True,
                "revision": "a" * 64,
                "branch": "agent/athr",
                "changes": [],
                "change_count": 0,
                "patch": "diff --git a/api/main.py b/api/main.py\n",
                "repositories": [
                    {
                        "repo": "org-a/api",
                        "mount_path": "api",
                        "base_sha": None,
                        "revision": "b" * 64,
                        "branch": "agent/athr",
                        "changes": [],
                        "change_count": 0,
                        "patch": "diff --git a/api/main.py b/api/main.py\n",
                    }
                ],
            }

    async def opened(_job: Any, repositories: Any, _store: Any) -> ChatWorkspace:
        return ChatWorkspace("athr", _StubManager(), repositories)  # type: ignore[arg-type]

    monkeypatch.setattr(ChatWorkspace, "at_host", opened)

    meta_res = client.get(f"/v1/agent/jobs/{job['id']}/git/metadata")
    assert meta_res.status_code == 200, meta_res.text
    assert meta_res.json()["repositories"][0]["repo"] == "org-a/api"

    diff_res = client.get(f"/v1/agent/jobs/{job['id']}/git")
    assert diff_res.status_code == 200, diff_res.text
    assert diff_res.json()["repositories"][0]["patch"].startswith("diff --git a/api/main.py")
    assert len(captured_mounts) == 2
    assert [m["repo"] for m in captured_mounts[0]] == ["org-a/api", "org-b/web"]

    # One lost repository is left out by the host, for the reason it is told.
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "org-a/api")
    assert client.get(f"/v1/agent/jobs/{job['id']}/git").status_code == 200
    assert [m.get("closed") for m in captured_mounts[-1]] == [None, "no_access"]

    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "org-c/other")
    assert client.get(f"/v1/agent/jobs/{job['id']}/git").status_code == 403
    assert len(captured_mounts) == 3

    # Single-repo serialization keeps repositories/repo/mount_path omitted when None.
    single_dump = AgentGitWorkspaceResponse(
        available=True,
        revision="c" * 64,
        branch="main",
        changes=[{"code": " M", "path": "a.py"}],
        change_count=1,
    ).model_dump()
    assert "repositories" not in single_dump
    assert "repo" not in single_dump["changes"][0]
    single_meta_dump = AgentGitWorkspaceMetadataResponse(
        available=True, revision="c" * 64, branch="main"
    ).model_dump()
    assert "repositories" not in single_meta_dump

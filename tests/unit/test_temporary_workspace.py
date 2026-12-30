"""A temporary workspace: one fixed empty commit, built on the host, never cloned.

The control plane records the commit's id as the base when it admits the
conversation, and the host builds the commit itself, so the two must agree to
the byte. These cases check that agreement against real Git, that the runner
builds the workspace instead of cloning one, and that a conversation without a
repository is never treated as a repository's: no project memory, no
repository check behind a goal.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tarfile
from dataclasses import replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from tests.support.process_backend import ProcessBackend
from tests.unit.test_goal_controller import FakeOwners
from tests.unit.test_runner_host_settings import _JOB

from cloud_agent.api.environments import RuntimeRefreshInput, refresh_runtime_environment
from cloud_agent.application.goals.controller import _check_access
from cloud_agent.memory.agent_memory import claim_agent_memories as _claim_agent_memories
from cloud_agent_host import source_preparation
from cloud_agent_host.source_preparation import prepare_temporary_worktree
from cloud_agent_host.workspace.workspace_git import run_git, run_git_metadata
from cloud_agent_shared.git.temporary_workspace import (
    TEMPORARY_WORKSPACE_BASE_SHA,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
_TEMPORARY_JOB = replace(_JOB, repo=None, base_sha=TEMPORARY_WORKSPACE_BASE_SHA)


_AGENT = {
    "GIT_AUTHOR_NAME": "Agent",
    "GIT_AUTHOR_EMAIL": "agent@example.com",
    "GIT_COMMITTER_NAME": "Agent",
    "GIT_COMMITTER_EMAIL": "agent@example.com",
}


def _git(workdir: str, *args: str, env: dict[str, str] | None = None) -> str:
    """Git with no user or system configuration, as the runner runs it."""
    hermetic = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        **(env or {}),
    }
    return subprocess.run(
        ["git", *args], cwd=workdir, env=hermetic, capture_output=True, text=True, check=True
    ).stdout.strip()


def _refuse_clone(**_kwargs: Any) -> str:
    raise AssertionError("a temporary workspace is never cloned")


def test_the_host_starts_main_on_the_fixed_commit_every_time(tmp_path) -> None:
    """One empty commit on main, nothing to commit, no remote, and the same id twice."""
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()

    commit = prepare_temporary_worktree(workdir=str(first))

    assert commit == TEMPORARY_WORKSPACE_BASE_SHA
    assert prepare_temporary_worktree(workdir=str(second)) == commit
    assert _git(str(first), "symbolic-ref", "HEAD") == "refs/heads/main"
    assert _git(str(first), "rev-list", "--count", "HEAD") == "1"
    assert _git(str(first), "status", "--porcelain") == ""
    assert _git(str(first), "remote") == ""
    assert sorted(path.name for path in first.iterdir()) == [".git"]


def test_the_web_app_knows_the_commit_whose_date_is_made_up(tmp_path) -> None:
    """The Commits tab gives no date for that commit, and one for every other."""
    source = (REPO_ROOT / "apps/frontend/src/lib/temporaryWorkspace.ts").read_text()
    named = re.search(r"TEMPORARY_WORKSPACE_COMMIT = '([0-9a-f]{40})';", source)
    assert named is not None
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    prepare_temporary_worktree(workdir=str(workspace))

    view = run_git(
        ProcessBackend(acknowledged_unsafe=True), workspace, TEMPORARY_WORKSPACE_BASE_SHA
    )

    assert [commit["sha"] for commit in view["commits"]] == [named[1]]


def test_the_changes_leave_out_caches_and_installed_dependencies(tmp_path, monkeypatch) -> None:
    """The Git view lists what the agent wrote, not the bytecode and packages it generated.

    A temporary workspace has no ``.gitignore`` of its own, so its local exclude
    file stands in for one: the Changes panel's list and its count leave the
    generated files out, and build output stays listed.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    prepare_temporary_worktree(workdir=str(workspace))
    written = ["main.py", "dist/index.html", "src/app.js"]
    generated = [
        "__pycache__/main.cpython-312.pyc",
        "src/__pycache__/util.cpython-312.pyc",
        "legacy.pyc",
        ".pytest_cache/v/cache/nodeids",
        ".venv/bin/python",
        "node_modules/left-pad/index.js",
    ]
    for name in written + generated:
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text("x\n")
    backend = ProcessBackend(acknowledged_unsafe=True)

    metadata = run_git_metadata(backend, workspace, TEMPORARY_WORKSPACE_BASE_SHA)
    view = run_git(backend, workspace, TEMPORARY_WORKSPACE_BASE_SHA)

    assert sorted(change["path"] for change in metadata["changes"]) == sorted(written)
    assert metadata["change_count"] == len(written)
    assert sorted(change["path"] for change in view["changes"]) == sorted(written)
    assert "pyc" not in view["patch"] and "node_modules" not in view["patch"]
    assert sorted(_git(str(workspace), "ls-files", "-o", "--exclude-standard").split()) == sorted(
        written
    )


def _older_than_the_rule(workspace: Path) -> None:
    """A workspace started before the host wrote the rule into new ones."""
    (workspace / ".git" / "info" / "exclude").write_text("")


def _repository_replaced_by_the_agent(workspace: Path) -> None:
    """``rm -rf .git && git init``; the next turn brings the base commit back, not the rule."""
    shutil.rmtree(workspace / ".git")
    _git(str(workspace), "init", "--quiet", "-b", "main", ".")
    _git(str(workspace), "commit", "--quiet", "--allow-empty", "-m", "mine", env=_AGENT)
    spare = workspace.parent / "spare"
    spare.mkdir()
    prepare_temporary_worktree(workdir=str(spare))
    _git(str(workspace), "fetch", "--quiet", str(spare), "main")


@pytest.mark.parametrize("lose", [_older_than_the_rule, _repository_replaced_by_the_agent])
def test_the_changes_leave_them_out_where_the_exclude_file_lacks_the_rule(
    tmp_path, monkeypatch, lose
) -> None:
    """The panel says caches and packages are not listed for every temporary workspace.

    The rule used to be written into ``.git/info/exclude`` once, as the workspace began, and Git
    lists a project's whole ``.venv`` wherever that file is without it.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    prepare_temporary_worktree(workdir=str(workspace))
    lose(workspace)
    for name in ("project/app.py", "project/.venv/lib/python3.12/site-packages/pip/main.py"):
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text("x\n")
    backend = ProcessBackend(acknowledged_unsafe=True)
    assert ".venv/lib" in _git(str(workspace), "status", "--porcelain", "--untracked-files=all")

    metadata = run_git_metadata(backend, workspace, TEMPORARY_WORKSPACE_BASE_SHA)
    view = run_git(backend, workspace, TEMPORARY_WORKSPACE_BASE_SHA)

    only_the_work = [{"code": "??", "path": "project/app.py"}]
    assert metadata["changes"] == view["changes"] == only_the_work
    assert metadata["change_count"] == 1
    assert metadata["revision"] == view["revision"]
    assert "site-packages" not in view["patch"]


def test_the_rule_hides_no_tracked_file_and_yields_to_the_workspaces_own_ignores(
    tmp_path, monkeypatch
) -> None:
    """A committed or added file stays listed, and so does one a ``.gitignore`` takes back."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "ignored-by-me").write_text("*.log\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    prepare_temporary_worktree(workdir=str(workspace))
    _git(str(workspace), "config", "core.excludesFile", str(tmp_path / "ignored-by-me"))
    for name in (
        "committed/.venv/a.py",
        "added/node_modules/b.js",
        "kept/.venv/c.py",
        "left-out/.venv/d.py",
        "run.log",
    ):
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text("x\n")
    _git(str(workspace), "add", "--force", "committed")
    _git(str(workspace), "commit", "--quiet", "-m", "keep the environment", env=_AGENT)
    _git(str(workspace), "add", "--force", "added")
    (workspace / "kept" / ".gitignore").write_text("!.venv/\n")
    backend = ProcessBackend(acknowledged_unsafe=True)

    metadata = run_git_metadata(backend, workspace, TEMPORARY_WORKSPACE_BASE_SHA)

    assert [change["path"] for change in metadata["changes"]] == [
        "added/node_modules/b.js",
        "committed/.venv/a.py",
        "kept/.gitignore",
        "kept/.venv/c.py",
    ]


def test_the_runner_builds_a_temporary_workspace_instead_of_cloning(monkeypatch) -> None:
    """No clone and no output branch: the import carries the empty repository on main."""
    monkeypatch.setattr(source_preparation, "prepare_worktree", _refuse_clone)
    monkeypatch.setattr(source_preparation, "checkout_output_branch", _refuse_clone)
    prefetch = source_preparation.GitSourcePrefetch(
        source_preparation.SourceRequest.for_job(_TEMPORARY_JOB),
        uid=1000,
        gid=1000,
        max_bytes=1 << 30,
    )
    imported: list[bytes] = []
    files = Mock()
    files.import_archive.side_effect = lambda _spec, _path, archive: imported.append(archive.read())

    assert prefetch.import_into(files, Mock()) == TEMPORARY_WORKSPACE_BASE_SHA

    with tarfile.open(fileobj=io.BytesIO(imported[0])) as archive:
        head = next(member for member in archive.getmembers() if member.name.endswith(".git/HEAD"))
        reference = archive.extractfile(head)
        assert reference is not None
        assert reference.read().strip() == b"ref: refs/heads/main"
        tops = {
            next((part for part in PurePosixPath(name).parts if part != "."), "")
            for name in archive.getnames()
        }
        assert tops <= {"", ".git"}, "an empty workspace has nothing but its repository"


def test_a_missing_temporary_base_is_rebuilt_not_cloned(monkeypatch) -> None:
    """A workspace that lost its base gets the same empty commit back, as a bundle."""
    monkeypatch.setattr(source_preparation, "prepare_worktree", _refuse_clone)
    bundles: list[dict[str, Any]] = []
    files = Mock()

    def capture_bundle(_spec, bundle, **kwargs):
        bundles.append({"bytes": bundle.read(), **kwargs})
        bundle.seek(0)

    files.import_base_bundle.side_effect = capture_bundle

    imported = source_preparation.import_retained_base(
        request=source_preparation.SourceRequest.for_job(_TEMPORARY_JOB),
        files=files,
        spec=Mock(),
        backend=Mock(),
    )

    assert imported == TEMPORARY_WORKSPACE_BASE_SHA
    assert bundles[0]["commit"] == TEMPORARY_WORKSPACE_BASE_SHA
    assert bundles[0]["bytes"].startswith(b"# v2 git bundle")


async def test_a_temporary_workspace_feeds_only_user_memory() -> None:
    """A claim reads the user scope with no repository and marks only its memories."""
    user_memory = {"id": "user-rule", "content": "Always label the axes in charts."}
    repository = SimpleNamespace(
        task_memories=AsyncMock(return_value={"repo": None, "project": [], "user": [user_memory]}),
        mark_memories_used=AsyncMock(),
    )

    memories = await _claim_agent_memories(repository, "owner", None)

    repository.task_memories.assert_awaited_once_with("owner", None)
    repository.mark_memories_used.assert_awaited_once_with("owner", ["user-rule"])
    assert memories == {"repo": None, "project": [], "user": [user_memory]}


async def test_a_goal_in_a_temporary_workspace_checks_no_repository(monkeypatch) -> None:
    """The owner's Agent access is still asked; there is no repository to ask about."""

    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a temporary workspace has no repository to check")

    monkeypatch.setattr("cloud_agent.application.conversation_access.require_entitled_repo", refuse)
    gateway = FakeOwners()
    turn = {
        "id": "ajob_1",
        "thread_id": "athr_1",
        "user_id": "owner",
        "repo": None,
        "archived_at": None,
        "thread_sandbox": None,
    }

    action = await _check_access(
        SimpleNamespace(source_control=None), turn, app_credentials=object(), owners=gateway
    )

    assert action is None
    assert gateway.asked == ["owner"]


async def test_a_goal_in_a_temporary_workspace_still_needs_agent_access() -> None:
    """Withdrawn access pauses the goal before any repository question arises."""
    gateway = FakeOwners()
    gateway.allowed = False
    turn = {
        "id": "ajob_1",
        "thread_id": "athr_1",
        "user_id": "owner",
        "repo": None,
        "archived_at": None,
        "thread_sandbox": None,
    }

    action = await _check_access(SimpleNamespace(source_control=None), turn, owners=gateway)

    assert action is not None
    assert action.kind == "pause"
    assert action.reason == "access_denied"


def _environment_store(repo: str | None) -> SimpleNamespace:
    job = {"id": "ajob_1", "user_id": "owner", "repo": repo, "environment_binding_id": "aenvb_1"}
    return SimpleNamespace(
        conversation_queries=SimpleNamespace(get_job=AsyncMock(return_value=job)),
        source_control=object(),
        environments=SimpleNamespace(
            refresh_runtime_environment=AsyncMock(return_value={"runtime_revision": 2})
        ),
    )


async def test_a_temporary_workspace_refreshes_its_runtime_variables(monkeypatch) -> None:
    """A workspace with no repository has no repository access to recheck."""

    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a temporary workspace has no repository to check")

    monkeypatch.setattr("cloud_agent.application.conversation_access.require_entitled_repo", refuse)
    store = _environment_store(None)

    result = await refresh_runtime_environment(
        "ajob_1", RuntimeRefreshInput(runtime_revision=1), {"user_id": "owner"}, store, object()
    )

    assert result == {"runtime_revision": 2}
    store.environments.refresh_runtime_environment.assert_awaited_once_with("owner", "aenvb_1", 1)


async def test_a_repository_workspace_still_rechecks_its_repository(monkeypatch) -> None:
    from cloud_agent.source_control.entitlement import RepoNotAllowed

    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise RepoNotAllowed("withdrawn")

    monkeypatch.setattr("cloud_agent.application.conversation_access.require_entitled_repo", refuse)
    store = _environment_store("owner/repo")

    with pytest.raises(HTTPException) as refused:
        await refresh_runtime_environment(
            "ajob_1", RuntimeRefreshInput(runtime_revision=1), {"user_id": "owner"}, store, object()
        )

    assert refused.value.status_code == 403
    store.environments.refresh_runtime_environment.assert_not_awaited()

"""Real-git tests: a workspace part Git cannot read costs the Changes view that part, by name."""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

import pytest
from fastapi import HTTPException
from tests.unit.test_workspace_git_view import _git, _repo, backend  # noqa: F401

from cloud_agent_host.workspace import workspace_git
from cloud_agent_host.workspace.workspace_git import run_git, run_git_metadata
from cloud_agent_shared.git.temporary_workspace import TEMPORARY_WORKSPACE_BASE_SHA

if TYPE_CHECKING:
    from pathlib import Path

#: A test has one user, so what another user may not read is what no one may.
closed_files = pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file of mode 0")


def _nested(repo: Path, name: str, *, commit: bool) -> None:
    (repo / name).mkdir()
    _git("init", "-q", cwd=repo / name)
    (repo / name / "main.py").write_text("print()\n")
    if commit:
        _git("add", "main.py", cwd=repo / name)
        _git("commit", "-q", "-m", "inner", cwd=repo / name)


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, str]:
    """A repository with one changed file, and the commit its changes are measured from."""
    repo = _repo(tmp_path / "ws")
    for name in ("b.txt", "folder/c.txt"):
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text("one\n")
        # Git reads a file as young as its index again.
        os.utime(repo / name, (1_700_000_000, 1_700_000_000))
    _git("add", ".", cwd=repo)
    _git("commit", "-q", "-m", "second", cwd=repo)
    base = _git("rev-parse", "HEAD", cwd=repo).strip()
    (repo / "a.txt").write_text("changed\n")
    return repo, base


def test_a_repository_inside_the_workspace_without_a_commit_is_left_out(backend, workspace):  # noqa: F811
    repo, base = workspace
    _nested(repo, "app", commit=False)
    _nested(repo, "[lib] x", commit=False)
    _nested(repo, "tool", commit=True)

    view = run_git(backend, repo, base)

    assert run_git_metadata(backend, repo, base)["change_count"] == 4
    assert view["left_out"] == [
        {"reason": "no_commit", "path": "[lib] x/"},
        {"reason": "no_commit", "path": "app/"},
    ]
    assert "+changed" in view["patch"]
    assert "b/tool" in view["patch"]
    assert "main.py" not in view["patch"]


@closed_files
def test_files_another_user_keeps_to_itself_are_left_out(backend, workspace):  # noqa: F811
    """New ones, one of the base with an edit, one committed since, and a folder of the base."""
    repo, base = workspace
    (repo / "b.txt").write_text("edited\n")
    (repo / "since.txt").write_text("since\n")
    _git("add", "since.txt", cwd=repo)
    _git("commit", "-q", "-m", "since", cwd=repo)
    (repo / "dev key\n.pem").write_text("key\n")
    closed = ["b.txt", "since.txt", "dev key\n.pem"]
    for name in closed:
        (repo / name).chmod(0)
    (repo / "folder").chmod(0)
    try:
        view = run_git(backend, repo, base)
        assert run_git_metadata(backend, repo, base)["available"]
    finally:
        (repo / "folder").chmod(0o755)

    assert sorted(entry["path"] for entry in view["left_out"]) == sorted([*closed, "folder/"])
    assert {entry["reason"] for entry in view["left_out"]} == {"unreadable"}
    assert view["patch"].count("diff --git ") == 1
    assert "+changed" in view["patch"]


@closed_files
@pytest.mark.parametrize("hidden", [None, "--assume-unchanged", "--skip-worktree"])
def test_a_closed_file_as_the_base_has_it_is_no_change(backend, workspace, hidden):  # noqa: F811
    """Unless the index says to pass over it: then nothing shows that it is as it was."""
    repo, base = workspace
    if hidden:
        _git("update-index", hidden, "b.txt", cwd=repo)
    (repo / "b.txt").chmod(0)

    summary = run_git_metadata(backend, repo, base)
    view = run_git(backend, repo, base)

    assert [change["path"] for change in summary["changes"]] == ["a.txt"]
    assert [change["path"] for change in view["changes"]] == ["a.txt"]
    assert view["left_out"] == ([{"reason": "unreadable", "path": "b.txt"}] if hidden else [])
    assert view["patch"].count("diff --git ") == 1


@closed_files
@pytest.mark.parametrize("mode", [0o600, 0o200])
def test_a_folder_that_cannot_be_searched_is_left_out(backend, workspace, mode):  # noqa: F811
    """With a new file and one of the base in it, or only a new one further down."""
    repo, base = workspace
    (repo / "folder" / "new.txt").write_text("new\n")
    (repo / "made" / "in [it]").mkdir(parents=True)
    (repo / "made" / "in [it]" / "new.txt").write_text("new\n")
    closed = [repo / "folder", repo / "made" / "in [it]"]
    for folder in closed:
        folder.chmod(mode)
    try:
        view = run_git(backend, repo, base)
        assert run_git_metadata(backend, repo, base)["available"]
    finally:
        for folder in closed:
            folder.chmod(0o755)

    assert view["left_out"] == [
        {"reason": "unreadable", "path": "folder/"},
        {"reason": "unreadable", "path": "made/in [it]/"},
    ]
    assert view["patch"].count("diff --git ") == 1
    assert "+changed" in view["patch"]


def test_a_view_that_holds_every_change_leaves_nothing_out(backend, workspace):  # noqa: F811
    repo, base = workspace

    assert run_git(backend, repo, base)["left_out"] == []


@pytest.mark.parametrize("base_given", [True, False])
def test_a_branch_without_a_commit_is_compared_with_the_base(backend, workspace, base_given):  # noqa: F811
    repo, base = workspace
    _git("checkout", "-q", "--orphan", "site", cwd=repo)
    (repo / "new.txt").write_text("new\n")

    summary = run_git_metadata(backend, repo, base if base_given else None)
    view = run_git(backend, repo, base if base_given else None)

    assert summary["branch"] == view["branch"] == "site"
    assert summary["revision"] == view["revision"]
    assert "new.txt" in {change["path"] for change in summary["changes"]}
    assert view["commits"] == []
    assert "+new" in view["patch"] and "+changed" in view["patch"]
    # Without a base, everything is new.
    assert ("b/b.txt" in view["patch"]) is not base_given


def test_a_repository_made_anew_shows_its_files_as_new(backend, workspace):  # noqa: F811
    repo, base = workspace
    shutil.rmtree(repo / ".git")
    _git("init", "-q", "-b", "main", cwd=repo)

    assert run_git_metadata(backend, repo, base)["change_count"] == 3
    assert run_git(backend, repo, base)["patch"].count("new file mode ") == 3


@pytest.mark.parametrize("commit", [True, False])
def test_a_temporary_workspace_s_base_may_be_gone(backend, workspace, commit):  # noqa: F811
    """That base is an empty commit, so a repository made anew can still be compared with it."""
    repo, _ = workspace
    shutil.rmtree(repo / ".git")
    _git("init", "-q", "-b", "main", cwd=repo)
    if commit:
        _git("add", ".", cwd=repo)
        _git("commit", "-q", "-m", "anew", cwd=repo)

    summary = run_git_metadata(backend, repo, TEMPORARY_WORKSPACE_BASE_SHA)
    view = run_git(backend, repo, TEMPORARY_WORKSPACE_BASE_SHA)

    assert summary["change_count"] == 3
    assert view["patch"].count("new file mode ") == 3
    assert [entry["subject"] for entry in view["commits"]] == (["anew"] if commit else [])


def test_a_repository_s_base_that_is_gone_is_still_an_error(backend, workspace):  # noqa: F811
    """Every file would read as new beside commits of the repository's own."""
    repo, _ = workspace

    with pytest.raises(HTTPException):
        run_git(backend, repo, "f" * 40)


def test_a_repository_of_another_user_is_read(backend, workspace, monkeypatch):  # noqa: F811
    """The agent's ``git init`` makes one, and the view runs as the sandbox's user."""
    repo, base = workspace
    monkeypatch.setitem(workspace_git.GIT_VIEW_ENV, "GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    _nested(repo, "tool", commit=True)

    assert run_git_metadata(backend, repo, base)["change_count"] == 2
    view = run_git(backend, repo, base)
    assert view["left_out"] == []
    assert "+changed" in view["patch"]

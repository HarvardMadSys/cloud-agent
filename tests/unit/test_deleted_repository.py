"""A chat whose agent deleted the workspace's repository: the next turn makes a new one.

The runner's own import runs here with real Git, on a directory that stands in for the container.
"""

from __future__ import annotations

import shutil
import stat
import subprocess
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_agent_runner_worktree import remote as remote
from tests.unit.test_workspace_git_view import _git, backend as backend, manager_of

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.turn import source_preparation
from cloud_agent_host.turn.source_preparation import SourceRequest, materialize
from cloud_agent_host.workspace_git import run_git

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _nothing(_workspace: Path) -> None:
    pass


def _empty_folder(workspace: Path) -> None:
    (workspace / ".git").mkdir()


def _link_to_nowhere(workspace: Path) -> None:
    (workspace / ".git").symlink_to(workspace.parent / "elsewhere")


class _Chat:
    """One workspace, and the import of its base as the runner makes it."""

    def __init__(self, tmp_path: Path, monkeypatch, backend, request: SourceRequest) -> None:
        self.workspace = tmp_path / "ws"
        self.workspace.mkdir()
        self.base = materialize(request, str(self.workspace))
        self._request = request
        self._backend = backend
        self._manager, self._spec = manager_of(self.workspace, tmp_path, monkeypatch)
        monkeypatch.setattr(source_preparation, "CHAT_WORKDIR", str(self.workspace))

    def next_turn(self) -> None:
        source_preparation.import_retained_base(
            request=self._request, manager=self._manager, spec=self._spec, backend=self._backend
        )

    def changes(self) -> list[dict[str, Any]]:
        return run_git(self._backend, self.workspace, self.base)["changes"]

    def git(self, *args: str) -> str:
        return _git(*args, cwd=self.workspace).strip()


def _assert_shared(repository: Path) -> None:
    """Each agent of a sandbox runs as a user of its own, in the group of the user who made it."""
    assert not repository.is_symlink()
    for entry in [repository, *repository.rglob("*")]:
        mode = entry.stat().st_mode
        assert mode & stat.S_IRGRP, entry
        # Git writes an object once and never again.
        if entry.is_dir() or "objects" not in entry.parts:
            assert mode & stat.S_IWGRP, entry


@pytest.fixture
def chat(tmp_path, monkeypatch, backend) -> _Chat:
    """A chat without a repository of its own."""
    return _Chat(
        tmp_path, monkeypatch, backend, SourceRequest(repo=None, base_sha=None, thread_id="athr_1")
    )


@pytest.mark.parametrize("left", [_nothing, _empty_folder, _link_to_nowhere])
def test_a_chat_goes_on_after_its_agent_deleted_the_repository(
    tmp_path, chat, left: Callable[[Path], None]
) -> None:
    (chat.workspace / "app.py").write_text("print()\n")
    (chat.workspace / "node_modules").mkdir()
    (chat.workspace / "node_modules" / "left-pad.js").write_text("x\n")
    shutil.rmtree(chat.workspace / ".git")
    left(chat.workspace)

    chat.next_turn()

    assert chat.changes() == [{"code": "??", "path": "app.py"}]
    assert chat.git("symbolic-ref", "HEAD") == "refs/heads/main"
    assert chat.git("rev-parse", "HEAD") == chat.base
    # The agent's own Git leaves the installed packages out, as in a new workspace.
    assert chat.git("status", "--porcelain") == "?? app.py"
    assert sorted(entry.name for entry in chat.workspace.iterdir()) == [
        ".git",
        "app.py",
        "node_modules",
    ]
    assert not (tmp_path / "elsewhere").exists()
    _assert_shared(chat.workspace / ".git")


def test_a_repositorys_chat_goes_on_from_its_base(tmp_path, monkeypatch, backend, remote) -> None:
    """Only the agent's own changes count as changes, and Git works on the short history."""
    base_url, repo, _first, _head = remote
    bare = tmp_path / "remotes" / "owner" / "name.git"
    for subject in ("third", "fourth"):
        tree = _git("rev-parse", "HEAD^{tree}", cwd=bare).strip()
        commit = _git("commit-tree", tree, "-p", "HEAD", "-m", subject, cwd=bare).strip()
        _git("update-ref", "HEAD", commit, cwd=bare)
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_: base_url)
    chat = _Chat(
        tmp_path,
        monkeypatch,
        backend,
        SourceRequest(repo=repo, base_sha=commit, thread_id="athr_1"),
    )
    tracked = sorted(chat.git("ls-files").splitlines())
    (chat.workspace / tracked[0]).write_text("changed by the agent\n")
    (chat.workspace / "new.txt").write_text("new\n")
    shutil.rmtree(chat.workspace / ".git")

    chat.next_turn()

    _assert_shared(chat.workspace / ".git")
    assert [change["path"] for change in chat.changes()] == [tracked[0], "new.txt"]
    assert chat.git("rev-parse", "HEAD") == chat.base == commit
    assert chat.git("log", "--format=%s").splitlines() == ["fourth", "third"]
    chat.git("add", "-A")
    chat.git("commit", "--quiet", "-m", "the agent's work")
    chat.git("gc", "--quiet", "--prune=now")
    chat.git("fsck", "--strict")


def test_a_repository_the_agent_started_again_stays_its_own(chat) -> None:
    """``rm -rf .git && git init``: the import adds the base's objects and nothing else."""
    shutil.rmtree(chat.workspace / ".git")
    chat.git("init", "--quiet", "-b", "mine")
    (chat.workspace / "committed.txt").write_text("1\n")
    chat.git("add", "committed.txt")
    chat.git("commit", "--quiet", "-m", "mine")
    (chat.workspace / "staged.txt").write_text("1\n")
    chat.git("add", "staged.txt")

    def state() -> list[str]:
        return [
            chat.git("show-ref", "--head"),
            chat.git("symbolic-ref", "HEAD"),
            chat.git("ls-files", "--stage"),
            chat.git("status", "--porcelain"),
            (chat.workspace / ".git" / "config").read_text(),
        ]

    before = state()
    chat.next_turn()

    assert state() == before
    assert chat.git("cat-file", "-t", chat.base) == "commit"


def test_a_repository_git_cannot_read_is_left_as_it_is(chat) -> None:
    """It may hold commits of the agent's."""
    (chat.workspace / ".git" / "HEAD").write_text("garbage\n")
    config = (chat.workspace / ".git" / "config").read_bytes()

    with pytest.raises(SandboxError):
        chat.next_turn()

    assert (chat.workspace / ".git" / "HEAD").read_text() == "garbage\n"
    assert (chat.workspace / ".git" / "config").read_bytes() == config


def test_a_failed_import_leaves_no_half_made_repository(chat, monkeypatch) -> None:
    shutil.rmtree(chat.workspace / ".git")
    real = subprocess.run

    def cut_short(argv, **options):
        if argv[0] == "/bin/sh":
            argv = [*argv[:-1], "0" * 40 + "^{commit}"]
        return real(argv, **options)

    monkeypatch.setattr(subprocess, "run", cut_short)
    with pytest.raises(SandboxError):
        chat.next_turn()

    assert list(chat.workspace.iterdir()) == []

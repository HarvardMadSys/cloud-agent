"""A chat whose agent deleted the workspace's repository: the next turn makes a new one.

The runner's own import runs here with real Git, on a directory that stands in for the container.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_agent_runner_worktree import remote as remote
from tests.unit.test_workspace_git_view import _git, backend as backend, manager_of

from cloud_agent_host import source_preparation
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.source_preparation import SourceRequest, materialize
from cloud_agent_host.workspace.workspace_git import run_git

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


#: A submodule here is another directory, which Git fetches from only when told to.
_LOCAL_FETCH = ("-c", "protocol.file.allow=always")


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

    def start_from(self, commit: str) -> None:
        """Make ``commit`` the chat's base; the files stay as they are."""
        self.base = commit
        self._request = replace(self._request, base_sha=commit)

    def next_turn(self) -> None:
        source_preparation.import_retained_base(
            request=self._request, files=self._manager.files, spec=self._spec, backend=self._backend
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


@pytest.fixture
def repository_chat(tmp_path, monkeypatch, backend, remote) -> _Chat:
    """A chat on the fourth commit of a repository, which has a submodule."""
    base_url, repo, _first, _head = remote
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_: base_url)
    library = tmp_path / "library"
    library.mkdir()
    _git("init", "--quiet", "-b", "main", cwd=library)
    (library / "lib.py").write_text("1\n")
    _git("add", "-A", cwd=library)
    _git("commit", "--quiet", "-m", "library", cwd=library)
    bare = tmp_path / "remotes" / "owner" / "name.git"
    work = tmp_path / "work"
    _git("clone", "--quiet", str(bare), str(work), cwd=tmp_path)
    _git(*_LOCAL_FETCH, "submodule", "--quiet", "add", str(library), "vendor/lib", cwd=work)
    _git("commit", "--quiet", "-m", "third", cwd=work)
    _git("commit", "--quiet", "--allow-empty", "-m", "fourth", cwd=work)
    _git("push", "--quiet", "origin", "HEAD", cwd=work)
    commit = _git("rev-parse", "HEAD", cwd=work).strip()
    request = SourceRequest(repo=repo, base_sha=commit, thread_id="athr_01", base_ref="release/2")
    chat = _Chat(tmp_path, monkeypatch, backend, request)
    assert chat.base == commit
    return chat


def test_a_repositorys_chat_goes_on_from_its_base(repository_chat) -> None:
    """Only the agent's own changes count as changes, and Git works on the short history."""
    chat = repository_chat
    (chat.workspace / "second.txt").write_text("changed by the agent\n")
    (chat.workspace / "new.txt").write_text("new\n")
    shutil.rmtree(chat.workspace / ".git")
    # An import that was killed may have left this.
    (chat.workspace / ".git-new-abc123").mkdir()
    (chat.workspace / ".git-new-abc123" / "HEAD").write_text("half made\n")

    chat.next_turn()

    _assert_shared(chat.workspace / ".git")
    # The files that did not change are not read again for every view.
    assert chat.git("diff-files", "--name-only") == "second.txt"
    assert [change["path"] for change in chat.changes()] == ["second.txt", "new.txt"]
    # The branches of a new chat's workspace.
    assert chat.git("symbolic-ref", "HEAD") == "refs/heads/agent/athr_01"
    assert chat.git("for-each-ref", "--format=%(refname) %(objectname)").splitlines() == [
        f"refs/heads/agent/athr_01 {chat.base}",
        f"refs/heads/release/2 {chat.base}",
    ]
    assert chat.git("log", "--format=%s").splitlines() == ["fourth", "third"]
    chat.git("add", "-A")
    chat.git("commit", "--quiet", "-m", "the agent's work")
    assert chat.git("show", "--name-only", "--format=").splitlines() == ["new.txt", "second.txt"]
    chat.git("gc", "--quiet", "--prune=now")
    chat.git("fsck", "--strict")


def test_a_submodule_whose_repository_went_too_can_be_set_up_again(repository_chat) -> None:
    """Its ``.git`` file still names the deleted one, which stops every command of Git's."""
    chat = repository_chat
    chat.git(*_LOCAL_FETCH, "submodule", "--quiet", "update", "--init")
    assert (chat.workspace / "vendor/lib/.git").is_file()
    (chat.workspace / "new.txt").write_text("new\n")
    shutil.rmtree(chat.workspace / ".git")

    chat.next_turn()

    assert (chat.workspace / "vendor/lib/lib.py").read_text() == "1\n"
    assert [change["path"] for change in chat.changes()] == ["new.txt"]
    chat.git("add", "-A")
    assert chat.git("diff", "--name-only", "HEAD") == "new.txt"
    shutil.rmtree(chat.workspace / "vendor/lib")
    chat.git(*_LOCAL_FETCH, "submodule", "--quiet", "update", "--init")
    assert chat.git("submodule", "status").startswith(
        _git("rev-parse", "HEAD", cwd=chat.workspace / "vendor/lib").strip()
    )


@pytest.mark.parametrize(
    ("pointer", "kept"),
    [
        ("gitdir: ../.git/modules/-x\n", False),
        ("gitdir: ../.git/modules/-x\r\n", False),
        ("gitdir: {elsewhere}\r\n", True),
        ("gitdir: /nowhere/that/can/be/reached\n", True),
        ("gitdir: ../.git/other\n", True),
        (None, True),
    ],
    ids=["deleted", "deleted-crlf", "elsewhere-crlf", "out-of-reach", "not-a-module", "unreadable"],
)
def test_only_the_pointers_into_the_deleted_repository_go(
    repository_chat, tmp_path, pointer: str | None, kept: bool
) -> None:
    """Whatever a submodule's folder is called, and whatever its ``.git`` file holds."""
    chat = repository_chat
    work = tmp_path / "work"
    _git("update-index", "--add", "--cacheinfo", f"160000,{chat.base},-x", cwd=work)
    _git("commit", "--quiet", "-m", "a submodule named like an option", cwd=work)
    _git("push", "--quiet", "origin", "HEAD", cwd=work)
    chat.start_from(_git("rev-parse", "HEAD", cwd=work).strip())
    folder = chat.workspace / "-x"
    folder.mkdir(exist_ok=True)
    named = (pointer or "gitdir: ../.git/modules/-x\n").format(elsewhere=tmp_path / "library/.git")
    (folder / ".git").write_bytes(named.encode())
    if pointer is None:
        (folder / ".git").chmod(0)
    shutil.rmtree(chat.workspace / ".git")

    chat.next_turn()

    assert chat.git("rev-parse", "HEAD") == chat.base
    if pointer is not None or os.geteuid() != 0:
        assert (folder / ".git").exists() is kept


def test_chats_of_one_sandbox_may_go_on_at_the_same_time(repository_chat, tmp_path) -> None:
    chat = repository_chat
    abandoned = tmp_path / "tmpfs" / "base-killed.bundle"
    abandoned.write_bytes(b"left by an import that was killed")
    os.utime(abandoned, (0, 0))
    for _ in range(3):
        shutil.rmtree(chat.workspace / ".git")
        with ThreadPoolExecutor(4) as chats:
            for turn in [chats.submit(chat.next_turn) for _ in range(4)]:
                turn.result()

        assert chat.git("rev-parse", "HEAD") == chat.base
        assert chat.git("status", "--porcelain") == ""
        assert not list(chat.workspace.glob(".git-new-*"))
        assert not list((tmp_path / "tmpfs").iterdir())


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

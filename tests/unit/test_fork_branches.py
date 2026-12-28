"""The branch of each repository in the copied workspace of a forked chat, with real Git."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest
from tests.support.local_sandbox import git, local_project

from cloud_agent_host.supervisor import workspace_copy

if TYPE_CHECKING:
    from pathlib import Path

_MINE, _FORKS = "agent/athr_01", "agent/athr_02"


def _move(workspace: Path) -> int:
    script = workspace_copy._BRANCH.replace("/workspace", str(workspace))
    return subprocess.run(
        ["/bin/sh", "-c", script, "sh", _MINE, _FORKS],
        cwd="/",
        env={"PATH": "/usr/bin:/bin", **workspace_copy._GIT_ENV},
        capture_output=True,
        check=False,
    ).returncode


def _branch(repository: Path) -> str:
    return git("symbolic-ref", "--short", "HEAD", cwd=repository)


@pytest.mark.parametrize(("broken", "sound"), [("api", "web"), ("web", "api")])
def test_a_broken_repository_keeps_no_other_on_the_originals_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str, sound: str
) -> None:
    workspace = local_project(tmp_path, monkeypatch).workspace
    head = git("rev-parse", "HEAD", cwd=workspace / sound)
    # As an interrupted command leaves it.
    (workspace / broken / ".git" / "HEAD").write_text("")

    assert _move(workspace) == 1

    assert _branch(workspace / sound) == _FORKS
    assert git("rev-parse", "HEAD", cwd=workspace / sound) == head
    assert (workspace / broken / ".git" / "HEAD").read_text() == ""


def test_a_repository_on_a_branch_of_its_own_stays_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = local_project(tmp_path, monkeypatch).workspace
    git("checkout", "-q", "-b", "mine", cwd=workspace / "api")

    assert _move(workspace) == 0

    assert _branch(workspace / "api") == "mine"
    assert _branch(workspace / "web") == _FORKS


@pytest.mark.parametrize("backend", ["--merge", "--apply"])
@pytest.mark.parametrize("end", ["--abort", "--skip"])
def test_a_stopped_rebase_ends_on_the_forks_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str, end: str
) -> None:
    workspace = local_project(tmp_path, monkeypatch).workspace
    api = workspace / "api"
    for branch, text in (("other", "theirs"), (_MINE, "mine")):
        git("checkout", "-q", *(["-b"] if branch == "other" else []), branch, cwd=api)
        (api / "clash").write_text(text)
        git("add", "clash", cwd=api)
        git("commit", "-qm", text, cwd=api)
    mine = git("rev-parse", "HEAD", cwd=api)
    with pytest.raises(subprocess.CalledProcessError):
        git("rebase", backend, "other", cwd=api)
    # As a tool with a umask of its own leaves it: the fork's user may not write it.
    (api / ".git" / f"rebase-{backend[2:]}" / "head-name").chmod(0o444)

    assert _move(workspace) == 0
    git("rebase", end, cwd=api)

    assert _branch(api) == _FORKS
    assert git("rev-parse", "HEAD", cwd=api) == (
        mine if end == "--abort" else git("rev-parse", "other", cwd=api)
    )
    assert git("rev-parse", _MINE, cwd=api) == mine


def test_a_bisect_ends_on_the_forks_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = local_project(tmp_path, monkeypatch).workspace
    api = workspace / "api"
    first = git("rev-parse", "HEAD", cwd=api)
    for number in range(4):
        git("commit", "-qm", str(number), "--allow-empty", cwd=api)
    last = git("rev-parse", "HEAD", cwd=api)
    git("bisect", "start", "HEAD", first, cwd=api)
    (api / ".git" / "BISECT_START").chmod(0o444)

    assert _move(workspace) == 0
    git("bisect", "reset", cwd=api)

    assert _branch(api) == _FORKS
    assert git("rev-parse", "HEAD", cwd=api) == git("rev-parse", _MINE, cwd=api) == last


def test_leftover_locks_hold_up_neither_the_move_nor_a_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = local_project(tmp_path, monkeypatch).workspace
    for lock in ("HEAD.lock", "index.lock"):
        (workspace / "api" / ".git" / lock).touch()

    assert _move(workspace) == 0
    git("commit", "-qm", "goes on", "--allow-empty", cwd=workspace / "api")

    assert _branch(workspace / "api") == _branch(workspace / "web") == _FORKS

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

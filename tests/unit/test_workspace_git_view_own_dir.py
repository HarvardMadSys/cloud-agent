"""Real-git tests: a view reads the workspace's configuration once, whatever kind of repository."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest
from fastapi import HTTPException
from tests.unit.test_workspace_git_view import (  # noqa: F401
    _IDENTITY,
    _git,
    _planted,
    _repo,
    backend,
)

from cloud_agent_host.workspace import workspace_git
from cloud_agent_host.workspace.workspace_git import run_git, run_git_metadata

if TYPE_CHECKING:
    from pathlib import Path

both_views = pytest.mark.parametrize("inspect", [run_git, run_git_metadata])


def _changed(repo: Path) -> Path:
    """``repo`` with one tracked file changed, which attributes give to the filter ``late``."""
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("*.txt filter=late\n")
    (repo / "a.txt").write_text("two\n")
    return repo


def _after_the_look(monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    """Run ``command`` as a process of the sandbox would, once the filters have been looked for."""
    monkeypatch.setattr(
        workspace_git,
        "NEUTRALIZE_GIT_FILTERS",
        f"{workspace_git.NEUTRALIZE_GIT_FILTERS}{command} || exit 1\n",
    )


def _configure(file: Path, key: str, value: Path) -> str:
    return shlex.join(["git", "config", "--file", str(file), key, str(value)])


def _state(repo: Path) -> dict[Path, bytes]:
    """The repository's own files but its objects: Git stores an empty one for a new file."""
    return {
        path: path.read_bytes()
        for path in (repo / ".git").rglob("*")
        if path.is_file() and "objects" not in path.parts
    }


@both_views
@pytest.mark.parametrize("included", [False, True])
def test_a_filter_configured_during_the_view_does_not_run(
    backend,  # noqa: F811
    tmp_path,
    monkeypatch,
    inspect,
    included,
):
    repo = _changed(_repo(tmp_path / "ws"))
    clean, clean_ran = _planted(tmp_path, "clean", "cat")
    written = repo / ".git" / "config"
    if included:
        written = repo / ".git" / "more config"
        written.touch()
        _git("config", "include.path", "more config", cwd=repo)
        _git("config", "includeIf.gitdir:/**.path", str(written), cwd=repo)
    _after_the_look(monkeypatch, _configure(written, "filter.late.clean", clean))

    view = inspect(backend, repo)

    assert view["changes"] == [{"code": " M", "path": "a.txt"}]
    assert str(clean) in written.read_text()
    assert not clean_ran.exists()


@both_views
def test_a_common_directory_named_during_the_view_is_not_followed(
    backend,  # noqa: F811
    tmp_path,
    monkeypatch,
    inspect,
):
    repo = _changed(_repo(tmp_path / "ws"))
    clean, clean_ran = _planted(tmp_path, "clean", "cat")
    # The repository itself, as its own ``commondir``: Git goes by the file wherever it is.
    (repo / ".git" / "commondir").write_text(f"{repo / '.git'}\n")
    _after_the_look(monkeypatch, _configure(repo / ".git" / "config", "filter.late.clean", clean))

    assert inspect(backend, repo)["change_count"] == 1
    assert not clean_ran.exists()


@pytest.mark.parametrize("own_config", [False, True])
def test_a_linked_worktree_has_its_own_head_index_and_configuration(
    backend,  # noqa: F811
    tmp_path,
    own_config,
):
    repo, linked = _repo(tmp_path / "ws"), tmp_path / "linked"
    _git("worktree", "add", "-q", "-b", "side", str(linked), cwd=repo)
    (tmp_path / "ignored").write_text("scratch\n")
    if own_config:
        _git("config", "extensions.worktreeConfig", "true", cwd=repo)
        _git("config", "--worktree", "core.excludesFile", str(tmp_path / "ignored"), cwd=linked)
    (linked / "a.txt").write_text("two\n")
    _git("add", "a.txt", cwd=linked)
    (linked / "scratch").write_text("scratch\n")
    assert (linked / ".git").is_file()

    view = run_git(backend, linked)

    assert view["branch"] == "side"
    untracked = [] if own_config else [{"code": "??", "path": "scratch"}]
    assert view["changes"] == [{"code": "M ", "path": "a.txt"}, *untracked]
    assert "-one\n+two\n" in view["patch"]
    assert run_git(backend, repo)["changes"] == []


@pytest.mark.parametrize("split_always", [False, True])
def test_a_split_index_is_read_and_the_repository_is_not_written(
    backend,  # noqa: F811
    tmp_path,
    split_always,
):
    repo = _repo(tmp_path / "ws")
    _git("update-index", "--split-index", cwd=repo)
    if split_always:
        _git("config", "core.splitIndex", "true", cwd=repo)
    (repo / "new.txt").write_text("new\n")
    # An old time in the index would have Git refresh it.
    os.utime(repo / "a.txt", (1_700_000_000, 1_700_000_000))
    before = _state(repo)

    view = run_git(backend, repo)

    assert view["changes"] == [{"code": "??", "path": "new.txt"}]
    assert "+new\n" in view["patch"]
    assert _state(repo) == before


def test_a_detached_head_a_linked_head_and_packed_refs_are_read(backend, tmp_path):  # noqa: F811
    repo = _repo(tmp_path / "ws")
    _git("pack-refs", "--all", cwd=repo)
    # As ``core.preferSymlinkRefs`` leaves it.
    (repo / ".git" / "HEAD").unlink()
    (repo / ".git" / "HEAD").symlink_to("refs/heads/main")
    assert run_git(backend, repo)["branch"] == "main"

    _git("checkout", "-q", "--detach", cwd=repo)
    view = run_git(backend, repo)
    assert view["branch"] == "HEAD (no branch)"
    assert [commit["subject"] for commit in view["commits"]] == ["first"]


def test_refs_packed_during_the_view_are_still_found(backend, tmp_path, monkeypatch):  # noqa: F811
    repo = _repo(tmp_path / "ws")
    _after_the_look(
        monkeypatch,
        f"env -u GIT_DIR -u GIT_WORK_TREE git -C {shlex.quote(str(repo))} pack-refs --all",
    )
    assert run_git(backend, repo)["commits"][0]["subject"] == "first"
    assert not (repo / ".git" / "refs" / "heads" / "main").exists()


def test_objects_borrowed_by_a_relative_path_are_read(backend, tmp_path):  # noqa: F811
    _repo(tmp_path / "lender")
    repo = tmp_path / "ws"
    _git("clone", "-q", "--shared", "lender", "ws", cwd=tmp_path)
    (repo / ".git" / "objects" / "info" / "alternates").write_text("../../../lender/.git/objects\n")
    assert run_git(backend, repo)["commits"][0]["subject"] == "first"


def test_a_repository_without_a_config_file_is_read(backend, tmp_path):  # noqa: F811
    repo = _repo(tmp_path / "ws")
    (repo / ".git" / "config").unlink()
    (repo / "a.txt").write_text("two\n")
    assert run_git(backend, repo)["changes"] == [{"code": " M", "path": "a.txt"}]


@both_views
def test_a_folder_without_a_working_tree_or_a_repository_is_an_error(
    backend,  # noqa: F811
    tmp_path,
    inspect,
):
    repo = _repo(tmp_path / "ws")
    _git("clone", "-q", "--bare", "ws", "bare", cwd=tmp_path)
    (tmp_path / "plain").mkdir()
    (tmp_path / "empty" / ".git").mkdir(parents=True)
    _git("config", "core.bare", "true", cwd=repo)
    for name in ("ws", "bare", "plain", "empty"):
        with pytest.raises(HTTPException) as refused:
            inspect(backend, tmp_path / name)
        assert refused.value.status_code == 502


#: As much of ``git lfs clean`` as a view runs: it stores the content in the repository's folder,
#: which it makes where there is none, and prints the pointer. CI's machines have no Git LFS.
_GIT_LFS = """#!/bin/sh
set -eu
[ "$1" = clean ]
objects="$(git rev-parse --absolute-git-dir)/lfs/objects"
mkdir -p "$objects"
cat > "$objects/incoming.$$"
oid=$(sha256sum < "$objects/incoming.$$" | cut -d " " -f 1)
size=$(wc -c < "$objects/incoming.$$")
mv "$objects/incoming.$$" "$objects/$oid"
printf 'version https://git-lfs.github.com/spec/v1\\noid sha256:%s\\nsize %s\\n' "$oid" "$size"
"""


@pytest.mark.parametrize("stored_here", [True, False])
def test_a_git_lfs_file_is_compared_as_its_pointer(
    backend,  # noqa: F811
    tmp_path,
    monkeypatch,
    stored_here,
):
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "git-lfs").write_text(_GIT_LFS)
    (tools / "git-lfs").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    # A machine with Git LFS may also name its long-running filter there.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    repo = _repo(tmp_path / "ws")
    _git("config", "filter.lfs.clean", "git-lfs clean -- %f", cwd=repo)
    _git("config", "filter.lfs.required", "true", cwd=repo)
    (repo / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n")
    (repo / "b.bin").write_bytes(b"a" * 5000)
    # Not by ``_git``, which has a PATH of its own.
    for command in (["add", "."], ["commit", "-q", "-m", "second"]):
        env = {**os.environ, **_IDENTITY}
        subprocess.run(["git", *command], cwd=repo, env=env, check=True, capture_output=True)
    if not stored_here:
        shutil.rmtree(repo / ".git" / "lfs")
    os.utime(repo / "b.bin", (1_700_000_000, 1_700_000_000))
    assert run_git(backend, repo)["changes"] == []

    (repo / "b.bin").write_bytes(b"b" * 5000)
    view = run_git(backend, repo)
    assert view["changes"] == [{"code": " M", "path": "b.bin"}]
    assert "+oid sha256:" in view["patch"]

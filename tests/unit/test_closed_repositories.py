"""A closed repository of a project stays closed by whatever name the sandbox gives its folder."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from tests.unit.test_multi_repo_workspace_git import _git, _init_subrepo

from cloud_agent_host import retained_workspace
from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.manager_api.workspaces import _parse_closed, _parse_mounts
from cloud_agent_host.retained_workspace import RetainedWorkspaceError
from cloud_agent_host.workspace_git import (
    GitMount,
    read_multi_base_file,
    run_multi_git,
    run_multi_git_metadata,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``api``, which is open, and ``web``, which is closed; each with a change."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    root = tmp_path / "workspace"
    root.mkdir()
    for name in ("api", "web"):
        _init_subrepo(root, name, {"main.txt": f"{name} base\n"})
        (root / name / "main.txt").write_text(f"{name} secret\n")
    return root


@pytest.fixture
def retained(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A chat whose helper programs run here, on ``workspace``."""
    monkeypatch.setattr(retained_workspace, "CHAT_WORKDIR", str(workspace))

    def exec_capture(_spec: Any, argv: list[str], *, input_bytes: Any = None, **_options: Any):
        return subprocess.run(
            [sys.executable, *argv[1:]], input=input_bytes, capture_output=True, check=False
        )

    backend = MagicMock()
    backend.manager.exec_capture = exec_capture
    return backend


def _read(retained: Any, path: str, closed: tuple[str, ...] = ("web",)) -> dict[str, Any]:
    return retained_workspace.read_retained_file(
        retained, path, max_preview_bytes=1000, max_directory_entries=50, closed=closed
    )


def _refused(call: Any) -> int:
    with pytest.raises(RetainedWorkspaceError) as refused:
        call()
    return refused.value.status_code


@pytest.mark.parametrize("path", ["web", "web/main.txt", "web/none", "web/deep/none"])
def test_no_file_program_enters_a_closed_folder(retained: Any, path: str) -> None:
    os.mkdir(os.path.join(retained_workspace.CHAT_WORKDIR, "web", "deep"))

    assert _refused(lambda: _read(retained, path)) == 423
    if path != "web":
        assert (
            _refused(lambda: retained_workspace.read_retained_bytes(retained, path, closed=["web"]))
            == 423
        )
        assert (
            _refused(
                lambda: retained_workspace.write_retained_file(
                    retained,
                    path,
                    "x",
                    max_write_bytes=100,
                    max_preview_bytes=100,
                    max_directory_entries=5,
                    closed=["web"],
                )
            )
            == 423
        )
    assert _read(retained, "api/main.txt")["content"] == "api secret\n"
    assert {entry["path"] for entry in _read(retained, "")["entries"]} == {"api", "web"}


def test_a_closed_folder_made_a_link_is_closed_where_it_leads(
    workspace: Path, retained: Any
) -> None:
    artifacts = workspace / ".cloud-agent-artifacts"
    artifacts.mkdir()
    (artifacts / "shot.png").write_bytes(b"")
    (workspace / "web").rename(artifacts / "moved")
    (artifacts / "moved" / "logo.png").write_bytes(b"")
    (workspace / "web").symlink_to(artifacts / "moved")

    assert _refused(lambda: _read(retained, ".cloud-agent-artifacts/moved/main.txt")) == 423
    images = retained_workspace.list_retained_images(retained, since=0, closed=["web"])
    assert [image["path"] for image in images["images"]] == [".cloud-agent-artifacts/shot.png"]


def _image(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "shot.png").write_bytes(b"")


@pytest.mark.parametrize(
    "place", ["web-fix", "api/web-fix", "api/deep/web-fix", ".cloud-agent-artifacts/web-fix"]
)
@pytest.mark.parametrize("kind", ["linked", "separate", "relative", "pruned"])
def test_another_checkout_of_a_closed_repository_is_closed_too(
    workspace: Path, retained: Any, place: str, kind: str
) -> None:
    web = workspace / "web"
    if kind == "separate":
        # The repository's own Git directory is outside of its folder.
        _git("init", "-q", "--separate-git-dir", str(workspace / "store"), cwd=web)
    (workspace / place).parent.mkdir(parents=True, exist_ok=True)
    _git("worktree", "add", "-q", str(workspace / place), cwd=web)
    git_file = workspace / place / ".git"
    if kind == "relative":
        target = git_file.read_text().removeprefix("gitdir: ").strip()
        git_file.write_text(f"gitdir: {os.path.relpath(target, git_file.parent)}\n")
    if kind == "pruned":
        subprocess.run(["rm", "-r", str(web / ".git" / "worktrees")], check=True)
    _image(workspace / place / "sub")
    _image(workspace / ".cloud-agent-artifacts")

    for path in (place, f"{place}/main.txt", f"{place}/sub/shot.png", f"{place}/new"):
        assert _refused(lambda path=path: _read(retained, path)) == 423
    images = retained_workspace.list_retained_images(retained, since=0, closed=["web"])
    assert [image["path"] for image in images["images"]] == [".cloud-agent-artifacts/shot.png"]
    # The open repository around it is read, without the checkout's files. Git takes those of a
    # checkout that lost its repository for the open one's, which is left out then.
    assert _read(retained, "api/main.txt")["content"] == "api secret\n"
    view = run_multi_git(_backend(), workspace, _mounts(workspace))
    left_out = kind == "pruned" and place.startswith("api/")
    assert ("+api secret" in view["patch"]) is not left_out
    assert "web base" not in view["patch"]
    # With every repository open nothing is refused.
    assert _read(retained, f"{place}/main.txt", ())["content"] == "web base\n"


def test_a_checkout_of_an_open_repository_stays_open(workspace: Path, retained: Any) -> None:
    _git("worktree", "add", "-q", str(workspace / "api-fix"), cwd=workspace / "api")

    assert _read(retained, "api-fix/main.txt")["content"] == "api base\n"


def test_a_git_name_that_is_a_pipe_does_not_hold_a_read(workspace: Path, retained: Any) -> None:
    (workspace / "scratch").mkdir()
    os.mkfifo(workspace / "scratch" / ".git")
    (workspace / "scratch" / "a").write_text("a")

    assert _read(retained, "scratch/a")["content"] == "a"


def _mounts(workspace: Path) -> list[GitMount]:
    base = _git("rev-list", "--max-parents=0", "HEAD", cwd=workspace / "api")
    return [
        GitMount("org/api", "api", base),
        GitMount("org/web", "web", "b" * 40, closed="no_access"),
    ]


def _backend() -> ProcessBackend:
    return ProcessBackend(acknowledged_unsafe=True)


def test_git_views_leave_a_closed_repository_out_with_the_reason(workspace: Path) -> None:
    mounts = _mounts(workspace)

    view = run_multi_git(_backend(), workspace, mounts)
    metadata = run_multi_git_metadata(_backend(), workspace, mounts)

    assert "+api secret" in view["patch"]
    assert "web" not in view["patch"]
    assert [(item["path"], item["reason"]) for item in view["left_out"]] == [("web/", "no_access")]
    assert [change["path"] for change in metadata["changes"]] == ["api/main.txt", "web/"]
    # Access that comes back is news to a page that shows the reason.
    reopened = [mounts[0], GitMount("org/web", "web", None)]
    again = run_multi_git_metadata(_backend(), workspace, reopened)
    assert again["revision"] != metadata["revision"]


def test_a_base_file_of_a_closed_repository_is_refused(workspace: Path) -> None:
    mounts = _mounts(workspace)
    found = read_multi_base_file(_backend(), workspace, mounts, "api/main.txt", max_bytes=100)
    assert found["size"] == len("api base\n")

    with pytest.raises(HTTPException) as refused:
        read_multi_base_file(_backend(), workspace, mounts, "web/main.txt", max_bytes=100)
    assert refused.value.status_code == 423


def _link(workspace: Path) -> None:
    (workspace / "api").rename(workspace / "old")
    (workspace / "api").symlink_to("web")


def _git_file(workspace: Path) -> None:
    (workspace / "api" / ".git").rename(workspace / "old")
    (workspace / "api" / ".git").write_text(f"gitdir: {workspace}/web/.git\n")


def _linked_git_folder(workspace: Path) -> None:
    (workspace / "api" / ".git").rename(workspace / "old")
    (workspace / "api" / ".git").symlink_to("../web/.git")


def _work_tree(workspace: Path) -> None:
    _git("config", "core.worktree", "../../web", cwd=workspace / "api")


def _work_tree_around(workspace: Path) -> None:
    _git("config", "core.worktree", str(workspace), cwd=workspace / "api")


def _borrowed_objects(workspace: Path) -> None:
    (workspace / "api/.git/objects/info").mkdir(exist_ok=True)
    (workspace / "api/.git/objects/info/alternates").write_text("../../../web/.git/objects\n")


def _borrowed_objects_unended(workspace: Path) -> None:
    (workspace / "api/.git/objects/info").mkdir(exist_ok=True)
    (workspace / "api/.git/objects/info/alternates").write_text("../../../web/.git/objects")


def _borrowed_objects_of_a_borrower(workspace: Path) -> None:
    _git("init", "-q", "between", cwd=workspace)
    (workspace / "between/.git/objects/info").mkdir(exist_ok=True)
    for borrower, lender in (("api", "between"), ("between", "web")):
        (workspace / borrower / ".git/objects/info/alternates").write_text(
            f"{workspace}/{lender}/.git/objects"
        )


def _borrowed_objects_under_a_quoted_name(workspace: Path) -> None:
    (workspace / 'a"b').symlink_to("web")
    (workspace / "api/.git/objects/info/alternates").write_text(f'{workspace}/a"b/.git/objects\n')


def _linked_objects(workspace: Path, *, through: Path | None = None) -> None:
    """The repository, with its objects at links to the other one's."""
    api, web = workspace / "api/.git", workspace / "web/.git"
    for store in (web / "objects").iterdir():
        at = (through or api / "objects") / store.name
        if at.is_dir():
            at.rename(at.with_name(f"own-{at.name}"))
        at.symlink_to(store)
    (api / "refs/heads/main").write_text(_git("rev-parse", "HEAD", cwd=workspace / "web"))


def _linked_objects_through_a_folder(workspace: Path) -> None:
    (workspace / "store").mkdir()
    _linked_objects(workspace, through=workspace / "store")
    (workspace / "api/.git/objects").rename(workspace / "old")
    (workspace / "api/.git/objects").symlink_to("../../store")


def _linked_object(workspace: Path) -> None:
    held = _git("rev-parse", "HEAD:main.txt", cwd=workspace / "web")
    at = workspace / "api/.git/objects" / held[:2]
    at.mkdir(exist_ok=True)
    (at / held[2:]).symlink_to(workspace / "web/.git/objects" / held[:2] / held[2:])


def _separate_git_folder(workspace: Path) -> None:
    _git("init", "-q", "--separate-git-dir", str(workspace / "store"), cwd=workspace / "web")
    (workspace / "api" / ".git").rename(workspace / "old")
    (workspace / "api" / ".git").write_text(f"gitdir: {workspace}/store\n")


def _linked_checkout(workspace: Path) -> None:
    (workspace / "api").rename(workspace / "old")
    _git("worktree", "add", "-q", str(workspace / "api"), cwd=workspace / "web")


@pytest.mark.parametrize(
    "trick",
    [
        _link,
        _git_file,
        _linked_git_folder,
        _work_tree,
        _work_tree_around,
        _borrowed_objects,
        _borrowed_objects_unended,
        _borrowed_objects_of_a_borrower,
        _borrowed_objects_under_a_quoted_name,
        _linked_objects,
        _linked_objects_through_a_folder,
        _linked_object,
        _separate_git_folder,
        _linked_checkout,
    ],
)
def test_an_open_repository_that_leads_into_a_closed_one_is_left_out(
    workspace: Path, trick: Any
) -> None:
    mounts = _mounts(workspace)
    trick(workspace)

    view = run_multi_git(_backend(), workspace, mounts)

    assert view["patch"] == ""
    assert view["commits"] == []
    assert [(item["path"], item["reason"]) for item in view["left_out"]] == [
        ("api/", "no_access"),
        ("web/", "no_access"),
    ]
    with pytest.raises(HTTPException) as refused:
        read_multi_base_file(_backend(), workspace, mounts, "api/main.txt", max_bytes=100)
    assert refused.value.status_code == 423


def test_borrowing_from_an_open_repository_closes_nothing(workspace: Path) -> None:
    mounts = _mounts(workspace)
    _git("init", "-q", "between", cwd=workspace)
    (workspace / "api/.git/objects/info/alternates").write_text(f"{workspace}/between/.git/objects")

    assert "+api secret" in run_multi_git(_backend(), workspace, mounts)["patch"]


def test_a_closed_folder_that_is_gone_closes_nothing_else(workspace: Path) -> None:
    mounts = _mounts(workspace)
    subprocess.run(["rm", "-r", str(workspace / "web")], check=True)

    assert "+api secret" in run_multi_git(_backend(), workspace, mounts)["patch"]


def test_the_host_refuses_a_closed_list_it_cannot_read() -> None:
    assert _parse_closed(None) == []
    assert _parse_closed('["web"]') == ["web"]
    for raw in ("web", "[]", '["../web"]', '"web"'):
        with pytest.raises(HTTPException):
            _parse_closed(raw)
    with pytest.raises(HTTPException):
        _parse_mounts('[{"repo":"org/web","mount_path":"web","closed":"maybe"}]')

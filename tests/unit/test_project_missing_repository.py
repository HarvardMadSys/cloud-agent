"""A project whose agent changed what its folders hold, and one whose starting commits are unknown.

The chat goes on, the other repositories are shown, and a repository is still measured from the
commit it was checked out at.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import HTTPException
from tests.support.local_sandbox import LocalProject, git, local_project
from tests.unit.test_runner_host_settings import _JOB
from tests.unit.test_runner_source_prefetch import Source, _run_turn

from cloud_agent.schemas.workspace import (
    AgentGitWorkspaceMetadataResponse,
    AgentGitWorkspaceResponse,
)
from cloud_agent_host.source_preparation import (
    _resident_base_ready,
    _retained_head,
    import_retained_base,
    missing_repository_bases,
)
from cloud_agent_host.turn import shared_live_attempt
from cloud_agent_host.turn.prepared_workspace import prepared_workspace_payload
from cloud_agent_host.workspace import workspace_git
from cloud_agent_host.workspace.project_repositories import missing_commits_script
from cloud_agent_host.workspace.workspace_git import (
    GitMount,
    read_base_file,
    read_multi_base_file,
    run_git,
    run_git_metadata,
    run_multi_git,
    run_multi_git_metadata,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalProject:
    """Two repositories checked out as a project's first turn leaves them."""
    return local_project(tmp_path, monkeypatch)


def _mounts(project: LocalProject, *, known: bool = True) -> list[GitMount]:
    return [
        GitMount(entry.repo, entry.mount_path, entry.base_sha if known else None)
        for entry in project.request.repositories
    ]


def _views(project: LocalProject, *, known: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    """What the Changes view reads of the project, as the control plane accepts it."""
    mounts = _mounts(project, known=known)
    summary = run_multi_git_metadata(project.backend, "/workspace", mounts, changes_limit=200)
    view = run_multi_git(project.backend, "/workspace", mounts)
    AgentGitWorkspaceMetadataResponse.model_validate(summary)
    AgentGitWorkspaceResponse.model_validate(view)
    return summary, view


def _delete(workspace: Path) -> None:
    shutil.rmtree(workspace / "web")


def _move(workspace: Path) -> None:
    (workspace / "web").rename(workspace / "frontend")


def _replace_by_a_file(workspace: Path) -> None:
    shutil.rmtree(workspace / "web")
    (workspace / "web").write_text("moved to another place\n")


def _replace_by_a_dangling_link(workspace: Path) -> None:
    shutil.rmtree(workspace / "web")
    (workspace / "web").symlink_to("nowhere")


def _make_anew(workspace: Path) -> None:
    shutil.rmtree(workspace / "web" / ".git")
    git("init", "-q", cwd=workspace / "web")
    git("add", "-A", cwd=workspace / "web")
    git("commit", "-q", "-m", "anew", cwd=workspace / "web")


_GONE = [_delete, _move, _replace_by_a_file, _replace_by_a_dangling_link]


@pytest.mark.parametrize("change", [*_GONE, _make_anew])
def test_the_others_are_shown_beside_a_repository_git_cannot_read(project, change):
    (project.workspace / "api" / "README.md").write_text("edited\n")
    change(project.workspace)

    summary, view = _views(project)

    # The folder counts as a change: the header must not say that nothing changed.
    assert [item["path"] for item in summary["changes"]] == ["api/README.md", "web/"]
    assert summary["change_count"] == view["change_count"] == 2
    assert summary["revision"] == view["revision"]
    assert "+++ b/api/README.md" in view["patch"]
    assert view["left_out"] == [
        {"reason": "no_repository", "path": "web/", "repo": "org/web", "mount_path": "web"}
    ]
    assert [entry["mount_path"] for entry in view["repositories"]] == ["api", "web"]


def test_a_project_git_can_read_nothing_of_is_an_error(project):
    for name in ("api", "web"):
        shutil.rmtree(project.workspace / name)

    with pytest.raises(HTTPException) as caught:
        _views(project)

    assert caught.value.status_code == 502


@pytest.mark.parametrize("change", _GONE)
def test_the_next_message_goes_on_without_a_repository_that_is_gone(project, change):
    change(project.workspace)

    assert _resident_base_ready("/workspace", project.request, project.backend)
    assert len(_retained_head(project.backend, project.request.repositories)) == 64


def test_only_the_repository_that_lost_its_base_is_fetched_again(project, monkeypatch):
    shutil.rmtree(project.workspace / "web" / ".git")
    api, web = project.request.repositories
    # Its starting commit was never recorded: there is none to fetch.
    request = replace(project.request, repositories=(replace(api, base_sha=None), web))
    imported: list[str] = []
    real = project.manager.files.import_base_bundle
    monkeypatch.setattr(
        project.manager.files,
        "import_base_bundle",
        lambda *args, **kwargs: (imported.append(kwargs["workdir"]), real(*args, **kwargs)),
    )

    import_retained_base(
        request=request, files=project.manager.files, spec=project.spec, backend=project.backend
    )

    assert imported == ["/workspace/web"]
    assert _resident_base_ready("/workspace", request, project.backend)


def test_a_commit_of_the_first_turn_stays_in_the_changes(project):
    """The control plane records where the repositories started only as the first turn ends."""
    readme = project.workspace / "api" / "README.md"
    readme.write_text("edited\n")
    git("commit", "-q", "-am", "the agent's", cwd=project.workspace / "api")

    summary, view = _views(project, known=False)
    before = read_multi_base_file(
        project.backend, "/workspace", _mounts(project, known=False), "api/README.md", max_bytes=99
    )

    assert [item["path"] for item in summary["changes"]] == ["api/README.md"]
    assert "-org/api two\n+edited\n" in view["patch"]
    assert before["size"] == len("org/api two\n")


def test_starting_commits_nobody_recorded_are_found_in_the_repositories(project):
    api, web = project.request.repositories
    git("commit", "-q", "--allow-empty", "-m", "the agent's", cwd=project.workspace / "api")
    git("commit", "-q", "--amend", "--allow-empty", "-m", "again", cwd=project.workspace / "api")
    unknown = tuple(replace(entry, base_sha=None) for entry in (api, web))

    assert missing_repository_bases(unknown, project.backend) == {
        "org/api": api.base_sha,
        "org/web": web.base_sha,
    }
    assert missing_repository_bases((api, unknown[1]), project.backend) == {"org/web": web.base_sha}
    assert missing_repository_bases((api, web), project.backend) == {}
    assert _retained_head(project.backend, unknown) == _retained_head(project.backend, (api, web))


def test_a_first_turn_that_finds_its_checkout_prepared_reports_where_it_started(
    project, monkeypatch
):
    """Its earlier attempt was lost, and with it the commits that it would have reported."""
    unknown = tuple(replace(entry, base_sha=None) for entry in project.request.repositories)

    changes = {"repo": None, "base_sha": None, "repositories": unknown}

    def configure(manager, _supervisor):
        manager.markers.read_prepared_workspace_marker.return_value = prepared_workspace_payload(
            replace(_JOB, **changes),
            container_id="same-container",
            base_sha="d" * 64,
            snapshot_id=None,
        )

    monkeypatch.setattr(
        shared_live_attempt,
        "missing_repository_bases",
        lambda repositories, _retained: missing_repository_bases(repositories, project.backend),
    )

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=changes,
        configure=configure,
    )

    assert turn.result == 0
    assert turn.imported == []
    bases = {entry.repo: entry.base_sha for entry in project.request.repositories}
    assert turn.control.settle_chat_sandbox.call_args.kwargs["repository_bases"] == bases
    assert turn.finish.call_args.kwargs["repository_bases"] == bases


def _without_git(workspace: Path) -> None:
    shutil.rmtree(workspace / "web" / ".git")


def _empty(workspace: Path) -> None:
    shutil.rmtree(workspace / "web")
    (workspace / "web").mkdir()


@pytest.mark.parametrize("change", [_without_git, _empty])
def test_a_repository_around_the_projects_does_not_stand_in_for_one(project, change):
    """The agent ran ``git init`` in /workspace as well."""
    root = project.workspace
    git("init", "-q", cwd=root)
    (root / "notes.txt").write_text("of the root\n")
    git("add", "notes.txt", cwd=root)
    git("commit", "-q", "-m", "root", cwd=root)
    before = git("count-objects", "-v", cwd=root)
    change(root)

    _, view = _views(project)
    assert [(item["path"], item["reason"]) for item in view["left_out"]] == [
        ("web/", "no_repository")
    ]
    assert not _resident_base_ready("/workspace", project.request, project.backend)
    import_retained_base(
        request=project.request,
        files=project.manager.files,
        spec=project.spec,
        backend=project.backend,
    )

    assert _resident_base_ready("/workspace", project.request, project.backend)
    assert (root / "web" / ".git").is_dir()
    assert git("count-objects", "-v", cwd=root) == before
    _, view = _views(project)
    deleted = [item["path"] for item in view["changes"]]
    assert deleted == ([] if change is _without_git else ["web/README.md"])


def _break_head(web: Path) -> None:
    (web / ".git" / "HEAD").write_text("nothing\n")


def _break_config(web: Path) -> None:
    (web / ".git" / "config").write_text("[core\n")


def _point_nowhere(web: Path) -> None:
    shutil.rmtree(web / ".git")
    (web / ".git").write_text("gitdir: /nowhere\n")


def _forbid(web: Path) -> None:
    (web / ".git").chmod(0)


def _forbid_new_objects(web: Path) -> None:
    shutil.rmtree(web / ".git")
    git("init", "-q", cwd=web)
    (web / ".git" / "objects").chmod(0o555)


@pytest.mark.parametrize(
    "damage", [_break_head, _break_config, _point_nowhere, _forbid, _forbid_new_objects]
)
def test_the_next_message_goes_on_without_a_repository_git_cannot_use(project, damage):
    if damage in {_forbid, _forbid_new_objects} and os.geteuid() == 0:
        pytest.skip("root may read and write everything")
    (project.workspace / "api" / "README.md").write_text("edited\n")
    web = project.workspace / "web"
    damage(web)
    try:
        assert _resident_base_ready("/workspace", project.request, project.backend)
        assert len(_retained_head(project.backend, project.request.repositories)) == 64
        _, view = _views(project)
        assert "+++ b/api/README.md" in view["patch"]
        assert [item["path"] for item in view["left_out"]] == ["web/"]
    finally:
        for path in (web / ".git", web / ".git" / "objects"):
            if path.exists():
                path.chmod(0o755)


def test_a_repository_that_lost_its_objects_gets_its_commit_back(project):
    objects = project.workspace / "web" / ".git" / "objects"
    shutil.rmtree(objects)
    objects.mkdir()

    assert not _resident_base_ready("/workspace", project.request, project.backend)
    import_retained_base(
        request=project.request,
        files=project.manager.files,
        spec=project.spec,
        backend=project.backend,
    )

    assert _resident_base_ready("/workspace", project.request, project.backend)
    assert _views(project)[1]["left_out"] == []


@pytest.mark.parametrize("command", ["cat-file", "rev-parse"])
@pytest.mark.parametrize("status", [126, 137])
def test_a_check_that_was_cut_off_is_no_answer(project, tmp_path, command, status):
    """Taken for a repository Git cannot open, it would let a turn run without its base."""
    (project.workspace / "web" / ".git" / "HEAD").write_text("nothing\n")
    wrapper = tmp_path / "bin" / "git"
    wrapper.parent.mkdir()
    wrapper.write_text(
        f'#!/bin/sh\n[ "$1" != {command} ] || exit {status}\nexec /usr/bin/git "$@"\n'
    )
    wrapper.chmod(0o755)

    def check(path: str) -> int:
        script = missing_commits_script([("web", "a" * 40)])
        return subprocess.run(
            ["/bin/sh", "-c", script], cwd=project.workspace, env={"PATH": path}, check=False
        ).returncode

    assert check("/usr/bin:/bin") == 0
    assert check(f"{wrapper.parent}:/usr/bin:/bin") == status


@pytest.mark.parametrize("on_stdout", [True, False])
def test_a_read_that_never_started_is_a_failed_read(project, monkeypatch, on_stdout):
    """Docker says so on either stream, in every kind of chat. It is no size and no missing file."""
    said = "OCI runtime exec failed: exec failed: unable to start container process\n"
    answer = (126, said, "") if on_stdout else (126, "", said)
    monkeypatch.setattr(workspace_git, "_run_sandbox", lambda *_args, **_kwargs: answer)
    base, mounts, where = "a" * 40, _mounts(project), "/workspace"
    reads: list[Callable[[], object]] = [
        lambda: read_base_file(project.backend, where, base, "README.md", max_bytes=99),
        lambda: read_multi_base_file(project.backend, where, mounts, "web/README.md", max_bytes=99),
        lambda: run_git(project.backend, where, base),
        lambda: run_git_metadata(project.backend, where, base, changes_limit=200),
        lambda: run_multi_git(project.backend, where, mounts),
        lambda: run_multi_git_metadata(project.backend, where, mounts, changes_limit=200),
    ]
    for read in reads:
        with pytest.raises(HTTPException) as caught:
            read()
        assert caught.value.status_code == 502


@pytest.mark.parametrize("depth", [(), ("--depth=1",)])
def test_a_repository_cloned_anew_is_measured_from_the_projects_commit(project, tmp_path, depth):
    """The agent deleted it, cloned it again after others had pushed, and works there."""
    origin, web = tmp_path / "origins" / "org" / "web.git", project.workspace / "web"
    (origin / "pushed.txt").write_text("by others\n")
    git("add", "-A", cwd=origin)
    git("commit", "-q", "-m", "three", cwd=origin)
    shutil.rmtree(web)
    git("clone", "-q", *depth, f"file://{origin}", "web", cwd=project.workspace)
    (web / "staged.txt").write_text("staged\n")
    git("add", "staged.txt", cwd=web)
    (web / "README.md").write_text("edited\n")

    def state() -> list[str]:
        commands = (["rev-parse", "HEAD"], ["for-each-ref"], ["status", "--porcelain"], ["diff"])
        return [git(*command, cwd=web) for command in commands]

    before = state()
    # A full clone holds the commit. A shallow one lacks it, and only that commit is brought in.
    assert _resident_base_ready("/workspace", project.request, project.backend) is not bool(depth)
    import_retained_base(
        request=project.request,
        files=project.manager.files,
        spec=project.spec,
        backend=project.backend,
    )

    assert _resident_base_ready("/workspace", project.request, project.backend)
    assert state() == before
    summary, view = _views(project)
    expected = ["web/README.md", "web/pushed.txt", "web/staged.txt"]
    assert [item["path"] for item in summary["changes"]] == expected
    assert view["left_out"] == []
    assert all(f"b/{path}" in view["patch"] for path in expected)


def _slow_reads(
    monkeypatch: pytest.MonkeyPatch, seconds: dict[str, float]
) -> list[tuple[str, float]]:
    """Let the summary of each folder take that long; return the folders read and the time given."""
    clock = [100.0]
    given: list[tuple[str, float]] = []

    def slow(_backend, folder, _base, *, timeout_s, **_kwargs):
        name = folder.rpartition("/")[2]
        given.append((name, timeout_s))
        clock[0] += min(seconds[name], timeout_s)
        if seconds[name] > timeout_s:
            raise HTTPException(status_code=408, detail="workspace command timed out")
        return {"revision": "a" * 64, "branch": "", "changes": [], "change_count": 0}

    monkeypatch.setattr(workspace_git.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(workspace_git, "run_git_metadata", slow)
    return given


@pytest.mark.parametrize(
    ("seconds", "given", "unread"),
    [
        ({"api": 5, "web": 50}, [("api", 30), ("web", 55)], []),
        # The quick one is read although the slow one comes first, which then has the rest.
        ({"api": 28, "web": 1}, [("api", 30), ("web", 32)], []),
        ({"api": 31, "web": 1}, [("api", 30), ("web", 30), ("api", 29)], ["api/"]),
        ({"api": 90, "web": 90}, [("api", 30), ("web", 30)], None),
    ],
)
def test_the_repositories_share_the_time_of_one_inspection(
    project, monkeypatch, seconds, given, unread
):
    """What was read in time is shown, and the rest is named."""
    times = _slow_reads(monkeypatch, seconds)

    def read() -> dict[str, Any]:
        return run_multi_git_metadata(project.backend, "/workspace", _mounts(project), timeout_s=60)

    if unread is None:
        with pytest.raises(HTTPException) as caught:
            read()
        assert caught.value.status_code == 408
    else:
        assert [item["path"] for item in read()["changes"]] == unread
    assert times == given


def test_a_repository_that_needs_more_than_its_share_is_read_again(project, monkeypatch):
    entries = [GitMount(f"org/{name}", name, "a" * 40) for name in "abcdef"]
    times = _slow_reads(monkeypatch, {**dict.fromkeys("abcdef", 1), "a": 12})

    view = run_multi_git_metadata(project.backend, "/workspace", entries, timeout_s=60)

    assert view["changes"] == []
    assert [name for name, _ in times] == ["a", "b", "c", "d", "e", "f", "a"]
    assert times[0][1] == 10 and times[-1][1] == 45


def test_a_repository_that_took_too_long_is_named_beside_the_patch(project, monkeypatch):
    (project.workspace / "api" / "README.md").write_text("edited\n")
    real = workspace_git.run_git

    def slow_web(backend, folder, base, **kwargs):
        if folder.endswith("/web"):
            raise HTTPException(status_code=408, detail="workspace command timed out")
        return real(backend, folder, base, **kwargs)

    monkeypatch.setattr(workspace_git, "run_git", slow_web)

    view = run_multi_git(project.backend, "/workspace", _mounts(project))
    AgentGitWorkspaceResponse.model_validate(view)

    assert "+++ b/api/README.md" in view["patch"]
    assert [(item["path"], item["reason"]) for item in view["left_out"]] == [("web/", "too_slow")]

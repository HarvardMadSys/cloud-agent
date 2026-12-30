"""Whether a new chat's workspace came to the end of its preparation, asked of real repositories."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from tests.support.local_sandbox import LocalProject, git, local_project, local_sandbox
from tests.unit.test_runner_host_settings import _JOB

from cloud_agent_host.container.chat_sandbox_models import CHAT_STATE_DIR, CHAT_WORKDIR
from cloud_agent_host.container.sandbox_files import SHARED_WORKSPACE_PERMISSIONS_SCRIPT
from cloud_agent_host.source_preparation import (
    WorktreeError,
    _retained_head,
    finished_workspace_commit,
    prepare_temporary_worktree,
)

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.container.retained_backend import RetainedChatBackend

_UNPINNED = replace(_JOB, repo=None, base_sha=None)


def _finish(workspace: Path, state: Path) -> None:
    """Run the last step of the preparation on ``workspace``."""
    state.mkdir(exist_ok=True)
    script = SHARED_WORKSPACE_PERMISSIONS_SCRIPT.replace(CHAT_STATE_DIR, str(state))
    subprocess.run(
        ["/bin/sh", "-c", script.replace(CHAT_WORKDIR, str(workspace))],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def single(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, RetainedChatBackend, str]:
    """An unfinished workspace of one repository, its backend and the commit it is at."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    commit = prepare_temporary_worktree(workdir=str(workspace))
    _manager, _spec, backend = local_sandbox(tmp_path / "sandbox", workspace, monkeypatch)
    return workspace, backend, commit


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalProject:
    return local_project(tmp_path, monkeypatch)


def _project_job(project: LocalProject) -> ClaimedJob:
    return replace(_UNPINNED, repositories=project.request.repositories)


def test_a_workspace_is_finished_only_after_the_last_step(single, tmp_path):
    workspace, backend, commit = single
    assert finished_workspace_commit(_UNPINNED, backend) is None

    _finish(workspace, tmp_path / "state")

    assert finished_workspace_commit(_UNPINNED, backend) == commit
    assert finished_workspace_commit(replace(_UNPINNED, base_sha=commit), backend) == commit


def test_an_empty_workspace_is_not_finished(tmp_path, monkeypatch):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _manager, _spec, backend = local_sandbox(tmp_path / "sandbox", workspace, monkeypatch)

    assert finished_workspace_commit(_UNPINNED, backend) is None


def test_the_owners_commits_do_not_move_the_commit_it_was_prepared_at(single, tmp_path):
    workspace, backend, commit = single
    _finish(workspace, tmp_path / "state")
    (workspace / "notes.md").write_text("mine\n")
    git("add", "-A", cwd=workspace)
    git("commit", "-q", "-m", "mine", cwd=workspace)

    assert finished_workspace_commit(_UNPINNED, backend) == commit


def test_a_workspace_without_the_commit_the_chat_is_pinned_to_is_another_one(single, tmp_path):
    workspace, backend, _commit = single
    _finish(workspace, tmp_path / "state")

    assert finished_workspace_commit(replace(_UNPINNED, base_sha="d" * 40), backend) is None


def test_a_finished_workspace_whose_commit_cannot_be_read_is_an_error(single, tmp_path):
    workspace, backend, _commit = single
    _finish(workspace, tmp_path / "state")
    (workspace / ".git" / "HEAD").write_text("damaged\n")

    with pytest.raises(WorktreeError):
        finished_workspace_commit(_UNPINNED, backend)


def test_a_finished_project_is_known_by_the_repositories_that_are_left(project, tmp_path):
    job = _project_job(project)
    assert finished_workspace_commit(job, project.backend) is None

    _finish(project.workspace, tmp_path / "state")
    whole = finished_workspace_commit(job, project.backend)
    shutil.rmtree(project.workspace / "web")

    assert whole == _retained_head(project.backend, project.request.repositories)
    assert finished_workspace_commit(job, project.backend) == whole


@pytest.mark.parametrize("kind", ["single", "project"])
def test_a_reset_that_is_cut_short_leaves_no_finished_workspace(
    kind, request, tmp_path, monkeypatch
):
    if kind == "single":
        workspace, backend, _commit = request.getfixturevalue("single")
        job = _UNPINNED
    else:
        found = request.getfixturevalue("project")
        workspace, backend, job = found.workspace, found.backend, _project_job(found)
    _finish(workspace, tmp_path / "state")
    assert finished_workspace_commit(job, backend) is not None
    captured: list[str] = []

    def capture(_spec, argv, **_options):
        captured.append(argv[-1])
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(backend.manager.files.commands, "exec_capture", capture)
    backend.manager.files.reset_unsettled_state(backend.spec)
    [script] = captured
    # Everything up to the removal of the files.
    before = script[: script.index("for root in ")].replace(CHAT_WORKDIR, str(workspace))
    monkeypatch.undo()
    subprocess.run(["/bin/sh", "-c", before], check=True, cwd=tmp_path)

    assert any(workspace.iterdir())
    _manager, _spec, again = local_sandbox(tmp_path / "again", workspace, monkeypatch)
    assert finished_workspace_commit(job, again) is None

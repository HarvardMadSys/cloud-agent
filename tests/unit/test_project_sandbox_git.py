"""A project's repositories in a retained sandbox: each Git command runs in the one it is about.

The commands go through the turn's own backend and a real process, so a directory that is not
passed on is seen here.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from tests.support.local_sandbox import LocalProject, git, local_project

from cloud_agent_host.container.sandbox import SandboxError, SandboxSpec
from cloud_agent_host.source_preparation import (
    SourceRequest,
    _resident_base_ready,
    import_retained_base,
)
from cloud_agent_host.workspace.workspace_git import (
    GitMount,
    read_multi_base_file,
    run_multi_git,
    run_multi_git_metadata,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalProject:
    """Two repositories checked out as a project's first turn leaves them."""
    return local_project(tmp_path, monkeypatch)


def _mounts(request: SourceRequest) -> list[GitMount]:
    return [GitMount(e.repo, e.mount_path, e.base_sha) for e in request.repositories]


def test_a_follow_up_finds_each_repositorys_base_in_the_sandbox(project):
    _workspace, request, _manager, _spec, backend = project

    assert _resident_base_ready("/workspace", request, backend)


def test_a_follow_up_imports_a_base_that_its_sandbox_lost(project):
    workspace, request, manager, spec, backend = project
    subprocess.run(["rm", "-rf", str(workspace / "web" / ".git")], check=True)
    assert not _resident_base_ready("/workspace", request, backend)

    import_retained_base(request=request, files=manager.files, spec=spec, backend=backend)

    assert _resident_base_ready("/workspace", request, backend)
    assert git("status", "--short", cwd=workspace / "web") == ""


def test_the_changes_of_each_repository_are_read_in_it(project):
    workspace, request, _manager, _spec, backend = project
    (workspace / "api" / "README.md").write_text("edited\n")
    mounts = _mounts(request)

    summary = run_multi_git_metadata(backend, "/workspace", mounts, changes_limit=100)
    view = run_multi_git(backend, "/workspace", mounts)
    before = read_multi_base_file(backend, "/workspace", mounts, "api/README.md", max_bytes=1000)

    assert [change["path"] for change in summary["changes"]] == ["api/README.md"]
    assert "+++ b/api/README.md" in view["patch"]
    assert before["size"] == len("org/api two\n")


def test_a_command_runs_only_in_the_workspace(project):
    *_rest, backend = project
    spec = SandboxSpec(argv=["true"], workdir="/workspace", env={})

    for outside in ("/", "/agent-state", "/workspace2"):
        with pytest.raises(SandboxError, match="workspace"):
            backend.spawn(replace(spec, workdir=outside))

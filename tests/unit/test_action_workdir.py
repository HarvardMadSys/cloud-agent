"""The folder an environment action runs in, and what its owner reads when there is none."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
from cloud_agent_shared.environment import EnvironmentAction


@pytest.fixture
def workdir(tmp_path):
    def run(_spec, argv, **_options):
        moved = [
            argument.replace("/workspace", str(tmp_path / "workspace"), 1) for argument in argv
        ]
        done = subprocess.run(moved, capture_output=True, check=False)
        done.stdout = done.stdout.replace(str(tmp_path).encode(), b"")
        return done

    root = tmp_path / "workspace"
    (root / "app").mkdir(parents=True)
    (root / "notes.txt").touch()
    (root / "out").symlink_to(tmp_path)
    backend = object.__new__(RetainedChatBackend)
    backend.manager, backend.spec = SimpleNamespace(exec_capture=run), None  # type: ignore[assignment]
    return lambda cwd: _TerminalManager._action_workdir(
        backend, EnvironmentAction(id="test", name="Test", command="true", cwd=cwd)
    )


def test_an_action_runs_in_its_folder(workdir):
    assert workdir(".") == "/workspace"
    assert workdir("app") == "/workspace/app"


@pytest.mark.parametrize(
    ("cwd", "said"),
    [
        ("missing", "folder 'missing' cannot be opened in the workspace"),
        ("notes.txt", "folder 'notes.txt' cannot be opened in the workspace"),
        ("out", "escapes workspace"),
    ],
)
def test_a_folder_that_cannot_be_used_is_named_for_what_it_is(workdir, cwd, said):
    with pytest.raises(HTTPException) as refused:
        workdir(cwd)
    assert refused.value.status_code == 422
    assert said in refused.value.detail

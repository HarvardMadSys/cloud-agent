"""The marker programs, and how the manager runs them.

The programs run for real against a temporary directory. In production they
run as guest root inside the exact container, expecting uid and gid 0. Here
they run as whoever runs the tests, told to expect that user instead: the
checks are the same checks, against a directory the test controls. What
production tells them is pinned at the manager's exec call instead.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.container import sandbox_markers as markers
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_shared.environment_snapshots import SETUP_MARKER_NAME

if TYPE_CHECKING:
    from pathlib import Path

NAME = "workspace-unfinished-v1"
LIMIT = 64


def _run(
    program: str, root: Path, *, stdin: bytes = b"", limit: int = LIMIT
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            program,
            str(root),
            NAME,
            str(limit),
            str(os.getuid()),
            str(os.getgid()),
        ],
        input=stdin,
        capture_output=True,
        check=False,
        timeout=30,
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    # The programs refuse a parent anyone else may write to.
    tmp_path.chmod(0o755)
    return tmp_path / markers.MARKER_ROOT.rsplit("/", 1)[-1]


def test_an_absent_marker_is_the_one_soft_outcome(root: Path) -> None:
    result = _run(markers._READ_PROGRAM, root)

    assert result.returncode == markers._ABSENT
    assert result.stdout == b""
    # The read created the private directory it reads from.
    assert stat.S_IMODE(root.stat().st_mode) == 0o700


def test_a_marker_is_published_privately_and_replaces_an_earlier_one(root: Path) -> None:
    assert _run(markers._WRITE_PROGRAM, root, stdin=b"first").returncode == 0
    # With no temporary file left beside it.
    assert stat.S_IMODE((root / NAME).stat().st_mode) == 0o600
    assert sorted(os.listdir(root)) == [NAME]
    assert _run(markers._WRITE_PROGRAM, root, stdin=b"first").returncode == 0
    assert _run(markers._READ_PROGRAM, root).stdout == b"first"

    assert _run(markers._WRITE_PROGRAM, root, stdin=b"second").returncode == 0
    assert _run(markers._READ_PROGRAM, root).stdout == b"second"


@pytest.mark.parametrize("payload", [b"", b"x" * (LIMIT + 1)])
def test_a_payload_outside_its_bound_is_never_written(root: Path, payload: bytes) -> None:
    result = _run(markers._WRITE_PROGRAM, root, stdin=payload)

    assert result.returncode != 0
    assert not (root / NAME).exists()


def test_a_symlinked_marker_fails_closed(root: Path, tmp_path: Path) -> None:
    root.mkdir(mode=0o700)
    (tmp_path / "elsewhere").write_bytes(b"forged")
    (root / NAME).symlink_to(tmp_path / "elsewhere")

    result = _run(markers._READ_PROGRAM, root)

    assert result.returncode not in (0, markers._ABSENT)
    assert b"marker file cannot be trusted" in result.stderr


@pytest.mark.parametrize(
    ("mode", "size"), [(0o644, 8), (0o600, LIMIT + 1)], ids=["shared mode", "over the limit"]
)
def test_a_marker_with_the_wrong_mode_or_size_fails_closed(
    root: Path, mode: int, size: int
) -> None:
    root.mkdir(mode=0o700)
    marker = root / NAME
    marker.write_bytes(b"x" * size)
    marker.chmod(mode)

    result = _run(markers._READ_PROGRAM, root)

    assert result.returncode not in (0, markers._ABSENT)
    assert b"marker file cannot be trusted" in result.stderr


def test_a_shared_marker_directory_fails_closed(root: Path) -> None:
    root.mkdir()
    root.chmod(0o755)

    result = _run(markers._READ_PROGRAM, root)

    assert result.returncode not in (0, markers._ABSENT)
    assert b"marker directory cannot be trusted" in result.stderr


def test_clearing_removes_the_marker_and_clearing_nothing_is_fine(root: Path) -> None:
    assert _run(markers._CLEAR_PROGRAM, root).returncode == 0
    _run(markers._WRITE_PROGRAM, root, stdin=b"fence")

    assert _run(markers._CLEAR_PROGRAM, root).returncode == 0
    assert _run(markers._READ_PROGRAM, root).returncode == markers._ABSENT


def _found(root: Path, workspace: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            markers._FOUND_PROGRAM,
            str(root),
            NAME,
            str(LIMIT),
            str(os.getuid()),
            str(os.getgid()),
            str(workspace),
        ],
        capture_output=True,
        check=False,
        timeout=30,
    )


@pytest.mark.parametrize("damage", ["none", "no HEAD", "FIFO as config", "no repository"])
def test_a_workspace_that_holds_anything_is_finished_unless_its_mark_is_there(
    root: Path, tmp_path: Path, damage: str
) -> None:
    """Whatever Git would say of it."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    assert _found(root, workspace).stdout == b"empty"
    if damage == "no repository":
        (workspace / ".hidden").touch()
    else:
        (workspace / ".git").mkdir()
    if damage == "FIFO as config":
        os.mkfifo(workspace / ".git" / "config")
    if damage == "none":
        (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert _found(root, workspace).stdout == b"finished"

    assert _run(markers._WRITE_PROGRAM, root, stdin=b"mark").returncode == 0
    assert _found(root, workspace).stdout == b"unfinished"

    assert _run(markers._CLEAR_PROGRAM, root).returncode == 0
    assert _found(root, workspace).stdout == b"finished"


def test_a_mark_or_a_workspace_that_cannot_be_read_is_no_answer(root: Path, tmp_path: Path) -> None:
    missing = _found(root, tmp_path / "nowhere")
    (root / NAME).symlink_to(tmp_path)
    forged = _found(root, tmp_path)

    for result in (missing, forged):
        assert result.returncode != 0
        assert result.stdout == b""


def test_the_markers_stay_where_retained_containers_carry_them() -> None:
    """Retained containers, their checkpoints and snapshots hold markers at this one path."""
    root = "/var/lib/freeinference-broker"
    assert root == markers.MARKER_ROOT


CONTAINER = "sha256:container-one"
PAYLOAD = b"receipt"
SETUP = (SETUP_MARKER_NAME, markers.SETUP_MARKER_MAX_BYTES)
UNFINISHED = (
    markers.UNFINISHED_WORKSPACE_MARKER_NAME,
    markers.UNFINISHED_WORKSPACE_MARKER_MAX_BYTES,
)

#: Each manager method that runs a program: the program, its marker and bound, and what it sends on
#: stdin.
INVOCATIONS = {
    "read_environment_setup_marker": (markers._READ_PROGRAM, SETUP, None),
    "write_environment_setup_marker": (markers._WRITE_PROGRAM, SETUP, PAYLOAD),
    "clear_environment_setup_marker": (markers._CLEAR_PROGRAM, SETUP, None),
    "mark_workspace_unfinished": (markers._WRITE_PROGRAM, UNFINISHED, markers._UNFINISHED_PAYLOAD),
    "mark_workspace_finished": (markers._CLEAR_PROGRAM, UNFINISHED, None),
    "found_workspace": (markers._FOUND_PROGRAM, UNFINISHED, None),
}


@pytest.mark.parametrize("method", list(INVOCATIONS))
def test_the_manager_runs_each_program_as_guest_root_trusting_only_root(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    program, (name, limit), sent = INVOCATIONS[method]
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="claude-code"
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    calls: list[tuple[list[str], dict[str, object]]] = []
    asks = method == "found_workspace"
    answer = b"finished" if asks else PAYLOAD

    def exec_capture(_spec: ChatSandboxSpec, argv: list[str], **options: object) -> SimpleNamespace:
        calls.append((list(argv), options))
        return SimpleNamespace(returncode=0, stdout=answer, stderr=b"")

    monkeypatch.setattr(manager.commands, "exec_capture", exec_capture)
    payload = (PAYLOAD,) if sent is PAYLOAD else ()

    getattr(manager.markers, method)(spec, *payload, expected_container_id=CONTAINER)

    ((argv, options),) = calls
    # Root, name and bound, then the only owner a program trusts: guest root.
    assert argv == [
        "python3",
        "-I",
        "-c",
        program,
        markers.MARKER_ROOT,
        name,
        str(limit),
        "0",
        "0",
        *(["/workspace"] if asks else []),
    ]
    assert options == {
        "workdir": "/",
        "timeout_s": 20,
        "user_uid": 0,
        "user_gid": 0,
        "expected_container_id": CONTAINER,
        "input_bytes": sent,
    }

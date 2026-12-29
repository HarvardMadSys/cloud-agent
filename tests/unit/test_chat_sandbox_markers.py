"""The marker programs, and how the manager runs them.

The programs run for real against a temporary directory. In production they
run as guest root inside the exact container, expecting uid and gid 0. Here
they run as whoever runs the tests, told to expect that user instead: the
checks are the same checks, against a directory the test controls. What
production tells them is pinned at the manager's exec call instead.
"""

from __future__ import annotations

import io
import os
import stat
import subprocess
import sys
import tarfile
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.container import sandbox_markers as markers
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_shared.environment_snapshots import SETUP_MARKER_NAME

if TYPE_CHECKING:
    from pathlib import Path
    from typing import BinaryIO

NAME = "final-archive-v1.json"
LIMIT = 64


def _run(
    program: str, root: Path, *extra: str, stdin: bytes = b"", limit: int = LIMIT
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
            *extra,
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
    return tmp_path / markers.INITIAL_ARCHIVE_MARKER_ROOT.rsplit("/", 1)[-1]


def test_an_absent_marker_is_the_one_soft_outcome(root: Path) -> None:
    result = _run(markers._READ_PROGRAM, root)

    assert result.returncode == markers._ABSENT
    assert result.stdout == b""
    # The read created the private directory it reads from.
    assert stat.S_IMODE(root.stat().st_mode) == 0o700


def test_a_different_marker_is_replaced_only_when_the_caller_says_so(root: Path) -> None:
    assert _run(markers._WRITE_PROGRAM, root, "0", stdin=b"first").returncode == 0
    # Published privately, with no temporary file left beside it.
    assert stat.S_IMODE((root / NAME).stat().st_mode) == 0o600
    assert sorted(os.listdir(root)) == [NAME]

    same = _run(markers._WRITE_PROGRAM, root, "0", stdin=b"first")
    refused = _run(markers._WRITE_PROGRAM, root, "0", stdin=b"second")
    assert same.returncode == 0
    assert refused.returncode != 0
    assert b"a different marker already exists" in refused.stderr
    assert _run(markers._READ_PROGRAM, root).stdout == b"first"

    assert _run(markers._WRITE_PROGRAM, root, "1", stdin=b"second").returncode == 0
    assert _run(markers._READ_PROGRAM, root).stdout == b"second"


@pytest.mark.parametrize("payload", [b"", b"x" * (LIMIT + 1)])
def test_a_payload_outside_its_bound_is_never_written(root: Path, payload: bytes) -> None:
    result = _run(markers._WRITE_PROGRAM, root, "0", stdin=payload)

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
    _run(markers._WRITE_PROGRAM, root, "0", stdin=b"fence")

    assert _run(markers._CLEAR_PROGRAM, root).returncode == 0
    assert _run(markers._READ_PROGRAM, root).returncode == markers._ABSENT


def test_deleting_removes_only_the_marker_the_caller_read(root: Path) -> None:
    _run(markers._WRITE_PROGRAM, root, "0", stdin=b"receipt")

    stale = _run(markers._DELETE_PROGRAM, root, stdin=b"another")
    assert stale.returncode != 0
    assert b"marker changed before deletion" in stale.stderr
    assert _run(markers._READ_PROGRAM, root).stdout == b"receipt"

    assert _run(markers._DELETE_PROGRAM, root, stdin=b"receipt").returncode == 0
    assert _run(markers._READ_PROGRAM, root).returncode == markers._ABSENT


def test_the_markers_stay_where_retained_containers_carry_them() -> None:
    """Retained containers, their checkpoints and snapshots hold markers at this one path."""
    root = "/var/lib/freeinference-broker"
    assert root == markers.INITIAL_ARCHIVE_MARKER_ROOT
    assert f"{root}/{NAME}" == markers.FINAL_ARCHIVE_MARKER_PATH


CONTAINER = "sha256:container-one"
PAYLOAD = b"receipt"
INITIAL = (markers.INITIAL_ARCHIVE_MARKER_NAME, markers.INITIAL_ARCHIVE_MARKER_MAX_BYTES)
SETUP = (SETUP_MARKER_NAME, markers.SETUP_MARKER_MAX_BYTES)
FINAL = (markers.FINAL_ARCHIVE_MARKER_NAME, markers.FINAL_ARCHIVE_MARKER_MAX_BYTES)
PREPARED = (
    markers.PREPARED_WORKSPACE_MARKER_NAME,
    markers.PREPARED_WORKSPACE_MARKER_MAX_BYTES,
)

#: Each manager method that runs a program: the program, its marker and bound,
#: what follows the five arguments every program takes, and whether it sends a
#: payload on stdin.
INVOCATIONS = {
    "read_initial_archive_marker": (markers._READ_PROGRAM, INITIAL, (), False),
    # The only safe retry proof: a different initial marker is never replaced.
    "write_initial_archive_marker": (markers._WRITE_PROGRAM, INITIAL, ("0",), True),
    "delete_initial_archive_marker": (markers._DELETE_PROGRAM, INITIAL, (), True),
    "read_environment_setup_marker": (markers._READ_PROGRAM, SETUP, (), False),
    "write_environment_setup_marker": (markers._WRITE_PROGRAM, SETUP, ("1",), True),
    "clear_environment_setup_marker": (markers._CLEAR_PROGRAM, SETUP, (), False),
    "read_running_final_archive_marker": (markers._READ_PROGRAM, FINAL, (), False),
    "write_final_archive_marker": (markers._WRITE_PROGRAM, FINAL, ("1",), True),
    "clear_final_archive_marker": (markers._CLEAR_PROGRAM, FINAL, (), False),
    "read_prepared_workspace_marker": (markers._READ_PROGRAM, PREPARED, (), False),
    # The latest unadmitted turn's tree is the one the next turn may keep.
    "write_prepared_workspace_marker": (markers._WRITE_PROGRAM, PREPARED, ("1",), True),
    # Only the marker the turn read: a newer one is not taken in its place.
    "delete_prepared_workspace_marker": (markers._DELETE_PROGRAM, PREPARED, (), True),
}


@pytest.mark.parametrize("method", list(INVOCATIONS))
def test_the_manager_runs_each_program_as_guest_root_trusting_only_root(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    program, (name, limit), extra, sends_payload = INVOCATIONS[method]
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="claude-code"
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    # The final marker's methods first check that this is the exact running container.
    monkeypatch.setattr(
        manager.exact,
        "require",
        lambda _spec: SimpleNamespace(container_id=CONTAINER, running=True),
    )
    calls: list[tuple[list[str], dict[str, object]]] = []

    def exec_capture(_spec: ChatSandboxSpec, argv: list[str], **options: object) -> SimpleNamespace:
        calls.append((list(argv), options))
        return SimpleNamespace(returncode=0, stdout=PAYLOAD, stderr=b"")

    monkeypatch.setattr(manager.commands, "exec_capture", exec_capture)
    payload = (PAYLOAD,) if sends_payload else ()

    getattr(manager.markers, method)(spec, *payload, expected_container_id=CONTAINER)

    ((argv, options),) = calls
    # Root, name and bound, then the only owner a program trusts: guest root.
    assert argv == [
        "python3",
        "-I",
        "-c",
        program,
        markers.INITIAL_ARCHIVE_MARKER_ROOT,
        name,
        str(limit),
        "0",
        "0",
        *extra,
    ]
    assert options == {
        "workdir": "/",
        "timeout_s": 20,
        "user_uid": 0,
        "user_gid": 0,
        "expected_container_id": CONTAINER,
        "input_bytes": PAYLOAD if sends_payload else None,
        # A stop copies the final marker when no program can start, and needs no room for one.
        "headroom": method
        not in {"read_running_final_archive_marker", "write_final_archive_marker"},
    }


class _FullContainer:
    """Docker for a running container that can start no program: ``cp`` alone reaches its files."""

    def __init__(self, manager: ChatSandboxManager, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tar: bytes | None = None
        current = SimpleNamespace(container_id=CONTAINER, running=True)
        refused = subprocess.CompletedProcess(
            [], 128, stdout=b"OCI runtime exec failed", stderr=b""
        )
        monkeypatch.setattr(manager.exact, "require", lambda _spec: current)
        monkeypatch.setattr(manager.commands, "exec_capture", lambda *_args, **_options: refused)
        monkeypatch.setattr(manager.exact, "run_bytes", self._copy_in)
        monkeypatch.setattr(manager.files, "export_archive", self._copy_out)

    def _copy_in(self, argv: list[str], *, stdin: BinaryIO, **_options: object) -> object:
        parent, _, name = markers.INITIAL_ARCHIVE_MARKER_ROOT.rpartition("/")
        assert argv[1:] == ["cp", "-", f"{CONTAINER}:{parent}"]
        with tarfile.open(fileobj=stdin) as copied, io.BytesIO() as marker:
            directory, entry = copied.getmembers()
            assert (directory.name, directory.mode) == (name, 0o700)
            with tarfile.open(fileobj=marker, mode="w") as archive:
                archive.addfile(entry, copied.extractfile(entry))
            self.tar = marker.getvalue()
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

    def _copy_out(
        self, _spec: ChatSandboxSpec, path: str, output: BinaryIO, **_options: object
    ) -> None:
        if self.tar is None:
            raise FileNotFoundError(path)
        output.write(self.tar)


def test_a_stop_marks_its_final_archive_in_a_container_that_can_start_no_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="claude-code"
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    _FullContainer(manager, monkeypatch)

    def read() -> bytes | None:
        return manager.markers.read_running_final_archive_marker(
            spec, expected_container_id=CONTAINER
        )

    assert read() is None
    manager.markers.write_final_archive_marker(spec, PAYLOAD, expected_container_id=CONTAINER)
    assert read() == PAYLOAD


def test_a_marker_the_program_does_not_trust_is_not_copied_instead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="claude-code"
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    container = _FullContainer(manager, monkeypatch)
    refused = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"marker cannot be trusted")
    monkeypatch.setattr(manager.commands, "exec_capture", lambda *_args, **_options: refused)

    with pytest.raises(SandboxError, match="cannot be trusted"):
        manager.markers.read_running_final_archive_marker(spec, expected_container_id=CONTAINER)
    with pytest.raises(SandboxError, match="could not be persisted"):
        manager.markers.write_final_archive_marker(spec, PAYLOAD, expected_container_id=CONTAINER)
    assert container.tar is None

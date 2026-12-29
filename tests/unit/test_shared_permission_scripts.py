"""Run the shared-permission scripts against a real directory tree.

The member pass runs at the end of every turn, so it must change only what the
turn left without its group bits: an entry that is already open keeps its
ctime, and a second pass over an unchanged tree changes nothing. These tests
run the scripts the manager builds, with the sandbox's two roots moved under a
temporary directory, as the user that owns the tree.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.container.chat_sandbox import (
    CHAT_STATE_DIR,
    CHAT_WORKDIR,
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.container.sandbox_files import SHARED_WORKSPACE_PERMISSIONS_SCRIPT

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="needs O_PATH and /proc/self/fd"
)


#: Root's override of file modes, which a sandbox's user never has.
_DAC_OVERRIDES = "--bounding-set=-dac_override,-dac_read_search"
_MODES_BIND = os.geteuid() != 0 or shutil.which("setpriv") is not None


def _walk(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` so that file modes bind it, as they bind the sandbox's users."""
    if os.geteuid() == 0:
        argv = ["setpriv", _DAC_OVERRIDES, *argv]
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def _member_pass(
    monkeypatch: pytest.MonkeyPatch, root: Path, *, uid: int | None = None, prefix: str = ""
) -> list[str]:
    """The member pass's command, for ``uid`` and ``root``'s trees, after ``prefix`` has run."""
    spec = ChatSandboxSpec(
        thread_id="athr_shared",
        sandbox_id="asbx_shared",
        generation=1,
        runtime_id="claude-code",
        resident_slot_capacity=2,
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    commands: list[list[str]] = []

    def capture(_spec, argv, **_kwargs):
        commands.append(argv)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(manager.commands, "exec_capture", capture)
    manager.files.normalize_member_files(
        spec, slot_id=0, user_uid=MEMBER_UID_BASE, user_gid=manager.backend.gid
    )
    ((*python, program, member, walks),) = commands
    assert python == ["python3", "-I", "-c"]
    assert member == str(MEMBER_UID_BASE)
    return [
        sys.executable,
        "-I",
        "-c",
        prefix + program,
        str(os.getuid() if uid is None else uid),
        _relocated(walks, root),
    ]


def _relocated(script: str, root: Path) -> str:
    """Point the script at ``root``'s two trees instead of the sandbox's roots."""
    moved = script.replace(CHAT_STATE_DIR, "\0state\0").replace(CHAT_WORKDIR, "\0work\0")
    assert CHAT_STATE_DIR not in moved and CHAT_WORKDIR not in moved
    return moved.replace("\0state\0", str(root / "agent-state")).replace(
        "\0work\0", str(root / "workspace")
    )


def _run(argv: list[str]) -> None:
    result = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def _make(path: Path, mode: int, *, directory: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if directory:
        path.mkdir(exist_ok=True)
    else:
        path.write_text(path.name)
    os.chmod(path, mode)
    return path


def _ctimes(root: Path) -> dict[Path, int]:
    return {path: path.lstat().st_ctime_ns for path in [root, *root.rglob("*")]}


def _settle() -> None:
    # A chmod stamps the current time; make any stamp a later one than the
    # ctimes recorded before it, even on a coarse kernel clock.
    time.sleep(0.05)


def test_the_member_pass_opens_what_the_turn_left_and_nothing_else(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    state = tmp_path / "agent-state"
    _make(workspace, 0o2775, directory=True)
    package = _make(workspace / "pkg", 0o755, directory=True)
    module = _make(workspace / "pkg" / "mod.py", 0o644)
    opened = _make(workspace / "done", 0o2775, directory=True)
    kept = _make(workspace / "done" / "ok.txt", 0o664)
    _make(state, 0o2775, directory=True)
    notes = _make(state / "notes.txt", 0o600)
    platform = _make(state / ".platform", 0o700, directory=True)
    receipt = _make(state / ".platform" / "receipt", 0o600)
    home = _make(state / "codex-homes" / "member-0", 0o700, directory=True)
    settings = _make(state / "claude" / "settings.json", 0o600)
    history = _make(state / "claude" / "projects" / "project", 0o700, directory=True)
    transcript = _make(state / "claude" / "projects" / "project" / "child.jsonl", 0o600)
    command = _member_pass(monkeypatch, tmp_path)
    untouched = {path: path.lstat().st_ctime_ns for path in (opened, kept)}
    _settle()

    _run(command)

    for directory in (package, history):
        assert _mode(directory) & 0o2070 == 0o2070, directory
    for file in (module, notes, transcript):
        assert _mode(file) & 0o060 == 0o060, file
    # Pruned: the platform's own files, members' private homes, and every
    # shared Claude file but the projects.
    assert _mode(platform) == 0o700 and _mode(receipt) == 0o600
    assert _mode(home) == 0o700
    assert _mode(settings) == 0o600
    # Already open: not changed, so not even its ctime moves.
    assert {path: path.lstat().st_ctime_ns for path in untouched} == untouched

    before = _ctimes(tmp_path)
    _settle()
    _run(command)
    assert _ctimes(tmp_path) == before, "a pass over an unchanged tree changes nothing"


def _data_directory(path: Path, mode: int) -> Path:
    """What ``initdb`` leaves of a PostgreSQL data directory."""
    _make(path / "PG_VERSION", mode & 0o640)
    _make(path / "base", mode, directory=True)
    return _make(path, mode, directory=True)


def test_the_member_pass_leaves_a_database_as_postgresql_wants_it(monkeypatch, tmp_path):
    """PostgreSQL starts only from a directory of mode 0700 or 0750 (``initdb -g``).

    A tool's other 0700 directories are still opened, also one that has the name but no such file.
    """
    workspace = tmp_path / "workspace"
    _make(workspace, 0o2775, directory=True)
    _make(tmp_path / "agent-state", 0o2775, directory=True)
    # The second is as made in a setgid directory, which is what the workspace is.
    databases = [
        _data_directory(workspace / "data", 0o700),
        _data_directory(workspace / "app" / "data", 0o2700),
        _data_directory(workspace / "group" / "data", 0o750),
        _data_directory(tmp_path / "agent-state" / "data", 0o700),
    ]
    renamed = _make(workspace / "dist", 0o700, directory=True)
    named = _make(workspace / "named", 0o700, directory=True)
    (named / "PG_VERSION").symlink_to(databases[0] / "PG_VERSION")
    exported = _data_directory(workspace / "exported", 0o755)
    before = {path: _ctimes(path) for path in databases}
    command = _member_pass(monkeypatch, tmp_path)
    _settle()

    _run(command)

    assert {path: _ctimes(path) for path in databases} == before
    for directory in (databases[1].parent, renamed, named, exported, exported / "base"):
        assert _mode(directory) & 0o2070 == 0o2070, directory


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to own files as another user")
def test_the_member_pass_leaves_every_other_users_entry_alone(monkeypatch, tmp_path):
    """Another user's directory and file are both skipped."""
    workspace = tmp_path / "workspace"
    _make(tmp_path / "agent-state", 0o2775, directory=True)
    _make(workspace, 0o2775, directory=True)
    theirs_dir = _make(workspace / "theirs", 0o755, directory=True)
    theirs_file = _make(workspace / "theirs.txt", 0o644)
    for path in (theirs_dir, theirs_file):
        os.chown(path, 54321, 54321)
    mine = _make(workspace / "mine.txt", 0o644)
    command = _member_pass(monkeypatch, tmp_path)

    _run(command)

    assert _mode(theirs_dir) == 0o755
    assert _mode(theirs_file) == 0o644
    assert _mode(mine) & 0o060 == 0o060


@pytest.mark.skipif(not _MODES_BIND, reason="needs setpriv to run as root without its override")
def test_the_member_pass_prints_nothing_of_what_it_cannot_reach(monkeypatch, tmp_path):
    """A turn can leave a tree with an error to report at every entry, at a path's length.

    The sandbox manager would hold every one of them. The pass fails, and says
    only where.
    """
    workspace = tmp_path / "workspace"
    _make(tmp_path / "agent-state", 0o2775, directory=True)
    _make(workspace, 0o2775, directory=True)
    sealed = _make(workspace / "sealed", 0o755, directory=True)
    for index in range(2000):
        (sealed / f"{index:04d}-{'x' * 200}").touch()
    # Readable but not searchable: the pass lists every name, then reaches none.
    os.chmod(sealed, 0o644)
    command = _member_pass(monkeypatch, tmp_path)

    try:
        result = _walk(command)
    finally:
        os.chmod(sealed, 0o755)

    assert result.returncode == 1
    assert result.stderr == f"files under {workspace} could not be opened to the group\n"


@pytest.mark.skipif(not _MODES_BIND, reason="needs setpriv to run as root without its override")
def test_the_member_pass_skips_a_directory_a_sibling_keeps_to_itself(monkeypatch, tmp_path):
    """A sibling's ``mkdir -m 700`` failed every other member's pass, and with it the turn.

    The pass runs as a member that owns nothing here, so the tree is a
    sibling's, and the sibling's directories are ones it cannot enter.
    """
    workspace = tmp_path / "workspace"
    state = tmp_path / "agent-state"
    _make(workspace, 0o2775, directory=True)
    _make(state, 0o2775, directory=True)
    kept = [
        _make(workspace / "theirs", 0o700, directory=True),
        _make(state / "theirs", 0o700, directory=True),
    ]
    for directory in kept:
        _make(directory / "inside.txt", 0o600)
        os.chmod(directory, 0o000)
    command = _member_pass(monkeypatch, tmp_path, uid=os.getuid() + 1)

    try:
        result = _walk(command)
    finally:
        for directory in kept:
            os.chmod(directory, 0o700)

    assert (result.returncode, result.stderr) == (0, "")
    assert all(_mode(directory / "inside.txt") == 0o600 for directory in kept)


@pytest.mark.skipif(not _MODES_BIND, reason="needs setpriv to run as root without its override")
def test_the_member_pass_still_fails_on_shared_history_it_cannot_search(monkeypatch, tmp_path):
    """In Claude's shared ``projects/``, a sibling's directory is conversation history.

    Skipped, it would be missing from the next member's resume without a
    word, so the pass fails there, naming the root, as before.
    """
    workspace = tmp_path / "workspace"
    projects = tmp_path / "agent-state" / "claude" / "projects"
    _make(workspace, 0o2775, directory=True)
    _make(projects, 0o2775, directory=True)
    history = _make(projects / "project" / "theirs", 0o700, directory=True)
    _make(history / "parent.jsonl", 0o600)
    os.chmod(history, 0o000)
    command = _member_pass(monkeypatch, tmp_path, uid=os.getuid() + 1)

    try:
        result = _walk(command)
    finally:
        os.chmod(history, 0o700)

    assert result.returncode == 1
    assert result.stderr == f"files under {projects} could not be opened to the group\n"


#: A sibling's swap at one exact step of the pass: ``STEP`` names the call it comes just before.
_SWAP_BEFORE = """
import os
_calls = {"pin": os.open, "chmod": os.chmod, "enter": os.open}
_real = _calls[STEP]
_swapped = []
def _swap_first(path, *args, **kwargs):
    due = path == "victim" and bool(args[0] & os.O_PATH) == (STEP == "pin")
    if not _swapped and (STEP == "chmod" or due):
        _swapped.append(path)
        os.rename(VICTIM, VICTIM + ".aside")
        os.symlink(PRIVATE, VICTIM)
    return _real(path, *args, **kwargs)
setattr(os, "chmod" if STEP == "chmod" else "open", _swap_first)
"""


@pytest.mark.parametrize(
    ("step", "kind"),
    [
        ("pin", "directory"),
        ("pin", "file"),
        ("chmod", "directory"),
        ("chmod", "file"),
        ("enter", "directory"),
    ],
)
def test_the_member_pass_never_follows_a_symlink_swapped_in_under_it(
    monkeypatch, tmp_path, step, kind
):
    """A sibling could have the member's own pass open its private directory to the group.

    The workspace is shared, so a sibling can replace an entry with a symlink after the pass has
    looked at it, and the member owns the private directory the symlink names.
    """
    directory = kind == "directory"
    workspace = _make(tmp_path / "workspace", 0o2775, directory=True)
    _make(tmp_path / "agent-state", 0o2775, directory=True)
    private = _make(tmp_path / "private", 0o700, directory=True)
    credential = _make(private / "credential", 0o600)
    victim = _make(workspace / "victim", 0o755 if directory else 0o644, directory=directory)
    target = private if directory else credential
    prefix = f"STEP, VICTIM, PRIVATE = {step!r}, {str(victim)!r}, {str(target)!r}\n{_SWAP_BEFORE}"

    result = subprocess.run(
        _member_pass(monkeypatch, tmp_path, prefix=prefix),
        capture_output=True,
        text=True,
        check=False,
    )

    assert victim.is_symlink(), "the swap never happened"
    assert _mode(private) == 0o700
    assert _mode(credential) == 0o600
    # A directory replaced by the time it is entered was not walked, so the pass says so.
    assert result.returncode == (1 if directory else 0), result.stderr
    if step != "pin":
        aside = _mode(workspace / "victim.aside")
        wanted = 0o2070 if directory else 0o060
        assert aside & wanted == wanted, "the entry it had pinned is the one it opens"


#: ``rm -rf build`` at one exact step of the pass, which has read the directory above by then.
_DELETE_BEFORE = """
import os, shutil
_listing, _open, _gone = os.scandir, os.open, []
def _delete():
    if not _gone:
        _gone.append(BUILD)
        shutil.rmtree(BUILD)
class _Listing:
    def __init__(self, entries):
        self.entries = entries
    def __enter__(self):
        return self
    def __exit__(self, *_error):
        self.entries.close()
    def __iter__(self):
        for entry in self.entries:
            if STEP == "stat" and entry.name == "build":
                _delete()
            yield entry
def _scandir(directory):
    if STEP == "list" and os.readlink("/proc/self/fd/%d" % directory) == BUILD:
        _delete()
    return _Listing(_listing(directory))
def _open_after(path, flags, **kwargs):
    if path == "build" and bool(flags & os.O_PATH) == (STEP == "pin") and STEP in ("pin", "enter"):
        _delete()
    return _open(path, flags, **kwargs)
os.scandir, os.open = _scandir, _open_after
"""


@pytest.mark.parametrize("step", ["stat", "pin", "enter", "list"])
def test_the_member_pass_stands_a_command_deleting_files_under_it(monkeypatch, tmp_path, step):
    """A command left in the background goes on working while the turn's end opens its files."""
    workspace = _make(tmp_path / "workspace", 0o2775, directory=True)
    _make(tmp_path / "agent-state", 0o2775, directory=True)
    build = workspace / "build"
    _make(build / "out" / "a.o", 0o600)
    os.chmod(build, 0o700)
    beside = [_make(workspace / name, 0o600) for name in ("a.txt", "z.txt")]
    prefix = f"STEP, BUILD = {step!r}, {str(build)!r}\n{_DELETE_BEFORE}"

    result = subprocess.run(
        _member_pass(monkeypatch, tmp_path, prefix=prefix),
        capture_output=True,
        text=True,
        check=False,
    )

    assert not build.exists(), "the deletion never happened"
    assert (result.returncode, result.stderr) == (0, "")
    assert all(_mode(path) & 0o060 == 0o060 for path in beside)


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to mount")
def test_the_member_pass_opens_a_mount_point_but_nothing_on_the_mount(monkeypatch, tmp_path):
    _make(tmp_path / "agent-state", 0o2775, directory=True)
    mounted = _make(tmp_path / "workspace" / "mounted", 0o755, directory=True)
    mount = subprocess.run(
        ["mount", "-t", "tmpfs", "-o", "mode=0755", "tmpfs", str(mounted)],
        capture_output=True,
        check=False,
    )
    if mount.returncode != 0:
        pytest.skip("this machine does not let root mount")
    try:
        inside = _make(mounted / "inside.txt", 0o600)
        _run(_member_pass(monkeypatch, tmp_path))
        assert _mode(mounted) & 0o2070 == 0o2070
        assert _mode(inside) == 0o600
    finally:
        subprocess.run(["umount", str(mounted)], check=True)


def test_the_new_chat_pass_opens_the_imported_tree_once(tmp_path):
    workspace = tmp_path / "workspace"
    state = tmp_path / "agent-state"
    _make(workspace, 0o2775, directory=True)
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    source = _make(workspace / "src", 0o755, directory=True)
    code = _make(workspace / "src" / "main.py", 0o644)
    opened = _make(workspace / "docs", 0o2775, directory=True)
    kept = _make(workspace / "docs" / "README", 0o664)
    _make(state, 0o2775, directory=True)
    config = _make(state / "config.toml", 0o600)
    # No agent runs as the user that owns the imported tree, so no agent could start this one.
    imported_data = _data_directory(workspace / "fixtures" / "data", 0o700)
    script = _relocated(SHARED_WORKSPACE_PERMISSIONS_SCRIPT, tmp_path)
    untouched = {path: path.lstat().st_ctime_ns for path in (opened, kept)}
    _settle()

    _run(["/bin/sh", "-c", script])

    assert _mode(source) & 0o2070 == 0o2070
    assert _mode(imported_data) & 0o2070 == 0o2070
    assert _mode(code) & 0o060 == 0o060
    assert _mode(config) & 0o060 == 0o060
    assert {path: path.lstat().st_ctime_ns for path in untouched} == untouched
    shared = subprocess.run(
        ["git", "-C", str(workspace), "config", "core.sharedRepository"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert shared.stdout.strip() == "group"
